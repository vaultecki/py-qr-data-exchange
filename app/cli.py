# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

import argparse
import getpass
import logging
import sys
from pathlib import Path

from qrcode import constants

from app import print_pdf, qr_multi_part, service

logger = logging.getLogger(__name__)


def setup_logging(verbose: bool):
    """Configures logging based on verbose flag."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format='%(levelname)s: %(message)s'
    )


def warn_many_parts(total_parts: int) -> bool:
    """Only warns instead of asking, so that scripts don't get stuck."""
    logger.warning(qr_multi_part.MultiPartQrProcessor.describe_many_parts(total_parts))
    return True


def read_password_file(filename: str) -> str:
    """Reads the password from a file, or from standard input for "-"."""
    data = sys.stdin.buffer.read() if filename == "-" else Path(filename).read_bytes()
    password = data.decode("utf-8-sig")
    # Only the line break at the end is dropped; spaces may be part of the password.
    password = password.removesuffix("\n").removesuffix("\r")
    if "\n" in password or "\r" in password:
        raise ValueError("it must contain the password on a single line")
    return password


def get_password(args, repeat: bool = False) -> str | None:
    """
    Returns the password, or None (after logging why) if there is no usable one.

    With `repeat`, a password that is typed in has to be entered twice.
    """
    if args.password_file:
        try:
            password = read_password_file(args.password_file)
        except UnicodeDecodeError:
            # The original message would contain parts of the password.
            logger.error("Cannot read password file: it is not UTF-8 text")
            return None
        except (OSError, ValueError) as e:
            logger.error(f"Cannot read password file: {e}")
            return None
    elif args.password:
        password = args.password
    else:
        password = getpass.getpass("Enter password: ")
        if password and repeat and getpass.getpass("Repeat password: ") != password:
            logger.error("The passwords do not match.")
            return None

    if not password:
        logger.error("Password cannot be empty.")
        return None
    return password


def add_password_arguments(parser):
    """Adds the options for the password; without them it is asked for."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        '--password-file',
        metavar='FILE',
        help='Read the password from the only line of this file ("-" for standard input)'
    )
    group.add_argument(
        '-p', '--password',
        help='Password. Not recommended: visible in the shell history and process list. '
             'Leave it out to be asked for the password, or use --password-file'
    )


def check_not_an_input(output_paths: list[Path], input_paths: list[Path]) -> None:
    """Refuses to overwrite a file that was selected as input, e.g. photo.png by its QR code."""
    inputs = {path.resolve() for path in input_paths}
    for path in output_paths:
        if path.resolve() in inputs:
            raise ValueError(
                f"The result would overwrite the input file {path}, choose another name with -o"
            )


def generate_qr(args):
    """Generates QR code(s) from one or more files/directories."""
    input_paths = [Path(p) for p in args.input]

    for input_path in input_paths:
        if not input_path.exists():
            logger.error(f"Input path not found: {input_path}")
            return 1

    if not args.print and (args.title or args.date or args.part_numbers):
        logger.error("--title, --date and --part-numbers can only be used with --print.")
        return 1
    try:
        details = print_pdf.PrintDetails(args.title, args.date, args.part_numbers)
    except ValueError as e:
        logger.error(str(e))
        return 1

    # There is no password recovery, so a typo would make the data unreadable.
    password = get_password(args, repeat=True)
    if password is None:
        return 1

    try:
        max_bytes = args.max_size or (service.PRINT_DEFAULT_BYTES if args.print else 2953)
        images, texts = service.generate_qr_from_paths(
            [str(p) for p in input_paths],
            password,
            max_bytes,
            warn_many_parts,
            service.PRINT_ERROR_CORRECTION if args.print else constants.ERROR_CORRECT_L,
        )

        if args.output:
            output_base = Path(args.output)
            output_dir = output_base.parent
            output_name = output_base.stem
            output_ext = output_base.suffix or '.png'
        else:
            output_dir = input_paths[0].parent
            output_name = input_paths[0].stem if len(input_paths) == 1 else "archive"
            output_ext = '.png'

        if args.print:
            filepath = output_dir / f"{output_name}.pdf"
            check_not_an_input([filepath], input_paths)
            filepath.write_bytes(print_pdf.create_pdf(images, details))
            logger.info(f"PDF with {len(images)} page(s) saved: {filepath}")
            logger.info("Test the printout by reading it back in before relying on it.")
        elif len(images) == 1:
            filepath = output_dir / f"{output_name}{output_ext}"
            check_not_an_input([filepath], input_paths)
            images[0].save(str(filepath))
            logger.info(f"QR code successfully saved: {filepath}")

            if args.show_text:
                print(f"\nQR code text:\n{texts[0]}\n")
        else:
            logger.info(f"Content was split into {len(images)} QR codes")

            filepaths = [
                output_dir / f"{output_name}_part{i}_of_{len(images)}{output_ext}"
                for i in range(1, len(images) + 1)
            ]
            check_not_an_input(filepaths, input_paths)
            for i, (qr_image, filepath) in enumerate(zip(images, filepaths, strict=True), 1):
                qr_image.save(str(filepath))
                logger.info(f"QR code {i}/{len(images)} saved: {filepath}")

        # Optional: Save QR texts to file
        if args.save_texts:
            text_file = output_dir / f"{output_name}_qr_texts.txt"
            check_not_an_input([text_file], input_paths)
            with text_file.open('w') as f:
                for i, text in enumerate(texts, 1):
                    f.write(f"# Part {i}/{len(texts)}\n")
                    f.write(text + "\n\n")
            logger.info(f"QR texts saved: {text_file}")

        return 0

    except Exception as e:
        logger.error(f"Error generating QR code: {e}")
        if args.verbose:
            logger.exception("Detailed error:")
        return 1


def read_qr(args):
    """Reads one or more QR codes from images."""
    input_files = args.input if isinstance(args.input, list) else [args.input]
    input_paths = [Path(f) for f in input_files]

    # Check if all files exist
    for input_file in input_paths:
        if not input_file.exists():
            logger.error(f"Input file not found: {input_file}")
            return 1

    try:
        if len(input_paths) == 1:
            qr_text = service.read_qr_from_image(str(input_paths[0]))
            qr_texts = [qr_text]
            logger.info("QR code successfully read.")
        else:
            qr_texts = service.read_multiple_qr_from_images([str(p) for p in input_paths])
            logger.info(f"{len(qr_texts)} QR codes successfully read.")

        if args.show_text:
            for i, text in enumerate(qr_texts, 1):
                print(f"\n--- QR Code {i} ---")
                print(text[:200] + "..." if len(text) > 200 else text)

        # If --output provided, decrypt and extract directly
        if args.output:
            password = get_password(args)
            if password is None:
                return 1

            try:
                extracted = service.decrypt_qr_data(qr_texts, password, args.output)
                logger.info(f"{len(extracted)} file(s) extracted to: {args.output}")
                for path in extracted:
                    logger.info(f"  {path}")
                return 0

            except qr_multi_part.DecryptionError as e:
                logger.error(f"Decryption failed: {e}")
                return 1

        return 0

    except service.QRCodeNotFoundError as e:
        logger.error(str(e))
        return 1
    except Exception as e:
        logger.error(f"Error reading QR code: {e}")
        if args.verbose:
            logger.exception("Detailed error:")
        return 1


def decrypt_text(args):
    """Decrypts one or more QR code texts directly."""
    if args.text_file:
        # Read texts from file
        text_file = Path(args.text_file)
        if not text_file.exists():
            logger.error(f"Text file not found: {text_file}")
            return 1

        with text_file.open() as f:
            content = f.read()

        # Parse multi-part text file (with # Part markers)
        qr_texts = []
        current_text = []
        for line in content.split('\n'):
            if line.startswith('# Part '):
                if current_text:
                    qr_texts.append(''.join(current_text).strip())
                    current_text = []
            elif line.strip():
                current_text.append(line)

        if current_text:
            qr_texts.append(''.join(current_text).strip())

        logger.info(f"{len(qr_texts)} QR texts loaded from file")
    else:
        # Single text
        qr_texts = [args.text]

    if not args.output:
        logger.error("Output directory must be specified (--output).")
        return 1

    password = get_password(args)
    if password is None:
        return 1

    try:
        extracted = service.decrypt_qr_data(qr_texts, password, args.output)
        logger.info(f"{len(extracted)} file(s) extracted to: {args.output}")
        for path in extracted:
            logger.info(f"  {path}")
        return 0

    except qr_multi_part.DecryptionError as e:
        logger.error(f"Decryption failed: {e}")
        return 1
    except Exception as e:
        logger.error(f"Error during decryption: {e}")
        if args.verbose:
            logger.exception("Detailed error:")
        return 1


def main():
    """Main function for CLI."""
    parser = argparse.ArgumentParser(
        description='QR Data Exchange - Encrypted file transfer via QR codes (Multi-Part Support)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Generate QR code(s) from a single file
  %(prog)s generate -i small_file.txt -o qrcode.png

  # Generate QR code(s) from multiple files and/or a folder
  %(prog)s generate -i file_a.txt file_b.pdf some_folder/

  # Create a PDF for a paper backup
  %(prog)s generate -i keys.txt --print -o backup.pdf

  # Read the password from a file, e.g. in scripts
  %(prog)s generate -i small_file.txt --password-file password.txt

  # Read QR code(s) and extract to a folder
  %(prog)s read -i qrcode.png -o restored/

  # Read multiple QR codes (multi-part)
  %(prog)s read -i qr_part1.png qr_part2.png qr_part3.png -o restored/

  # Decrypt text directly
  %(prog)s decrypt -t "BASE64STRING..." -o restored/

  # Multi-part from text file
  %(prog)s decrypt --text-file qr_texts.txt -o restored/
        """
    )

    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Verbose output (debug mode)'
    )

    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    # Generate Command
    generate_parser = subparsers.add_parser(
        'generate',
        help='Generates QR code(s) from one or more files/directories'
    )
    generate_parser.add_argument(
        '-i', '--input',
        required=True,
        nargs='+',
        help='Input file(s) and/or directory(ies)'
    )
    generate_parser.add_argument(
        '-o', '--output',
        help='Output file/prefix for QR code(s) (default: derived from input)'
    )
    add_password_arguments(generate_parser)
    generate_parser.add_argument(
        '--max-size',
        type=int,
        help='Maximum size per QR code in bytes (default: 2953, with --print: '
             f'{service.PRINT_DEFAULT_BYTES})'
    )
    print_group = generate_parser.add_argument_group(
        'printing', f'{print_pdf.VISIBLE_DETAILS_NOTE} They are left out by default.'
    )
    print_group.add_argument(
        '--print',
        action='store_true',
        help='Create an A4 PDF for paper backups: one QR code per page, coarser and more '
             'tolerant of damage, with instructions for restoring'
    )
    print_group.add_argument('--title', default='', help='Print this title on every page')
    print_group.add_argument('--date', action='store_true', help="Print today's date")
    print_group.add_argument(
        '--part-numbers', action='store_true', help='Print "Part X of Y" on every page'
    )
    generate_parser.add_argument(
        '--show-text',
        action='store_true',
        help='Show QR code text'
    )
    generate_parser.add_argument(
        '--save-texts',
        action='store_true',
        help='Save QR texts to text file (for multi-part)'
    )

    # Read Command
    read_parser = subparsers.add_parser(
        'read',
        help='Reads one or more QR codes from images'
    )
    read_parser.add_argument(
        '-i', '--input',
        required=True,
        nargs='+',
        help='QR code image file(s)'
    )
    read_parser.add_argument(
        '-o', '--output',
        help='Output directory (automatically decrypts and extracts here if provided).'
    )
    add_password_arguments(read_parser)
    read_parser.add_argument(
        '--show-text',
        action='store_true',
        help='Show QR code texts'
    )

    # Decrypt Command
    decrypt_parser = subparsers.add_parser(
        'decrypt',
        help='Decrypts QR code text(s) directly'
    )
    text_group = decrypt_parser.add_mutually_exclusive_group(required=True)
    text_group.add_argument(
        '-t', '--text',
        help='QR code text (base64 encoded)'
    )
    text_group.add_argument(
        '--text-file',
        help='File with QR texts (for multi-part)'
    )
    decrypt_parser.add_argument(
        '-o', '--output',
        required=True,
        help='Output directory to extract the recovered files/folders into.'
    )
    add_password_arguments(decrypt_parser)

    args = parser.parse_args()

    setup_logging(args.verbose)

    if not args.command:
        parser.print_help()
        return 1

    if args.password:
        logger.warning(
            "A password given with -p/--password is visible in the shell history and process "
            "list. Leave it out to be asked for it, or use --password-file."
        )

    # Execute the corresponding command
    if args.command == 'generate':
        return generate_qr(args)
    if args.command == 'read':
        return read_qr(args)
    if args.command == 'decrypt':
        return decrypt_text(args)

    return 0


if __name__ == '__main__':
    sys.exit(main())
