import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

try:
    import fitz
except ImportError:
    fitz = None


# -------------------- CONFIGURATION --------------------

PROFILES = {
    "fast": {
        "garbage": 2,
        "deflate": True
    },
    "standard": {
        "garbage": 4,
        "deflate": True,
        "clean": True
    },
    "thorough": {
        "garbage": 4,
        "deflate": True,
        "clean": True,
        "deflate_images": True,
        "deflate_fonts": True
    }
}

PROFILE_DESCRIPTIONS = {
    "fast": "light optimization",
    "standard": "balanced optimization",
    "thorough": "additional stream compression"
}


# -------------------- UTILITIES --------------------

def savings_percent(before, after):
    return (1 - after / before) * 100 if before else 0


def format_size(size):
    value = float(size)

    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024 or unit == "TB":
            return f"{value:.2f} {unit}"

        value /= 1024


def clean_path(value):
    value = value.strip()

    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]

    return value


def prompt_path(message):
    return clean_path(input(message))


def compression_bar(before, after, width=25):
    ratio = max(0, min(1, after / before)) if before > 0 else 0
    filled = round(ratio * width)

    return "#" * filled + "-" * (width - filled)


# -------------------- DATA MODELS --------------------

@dataclass
class CompressionResult:
    source: Path
    destination: Path
    before: int
    after: int
    original_kept: bool

    @property
    def savings(self):
        return savings_percent(self.before, self.after)

    @property
    def saved_bytes(self):
        return self.before - self.after


# -------------------- COMPRESSION ENGINE --------------------

class PDFCompressor:
    def __init__(self, folder, profile="standard", size_guard=True):
        self.folder = Path(folder)
        self.profile = profile
        self.size_guard = size_guard

    def create_temp_file(self):
        fd, name = tempfile.mkstemp(
            prefix=".compress_",
            suffix=".pdf",
            dir=self.folder
        )

        os.close(fd)
        return Path(name)

    def reserve_destination(self, name):
        base = self.folder / name
        counter = 0

        while True:
            if counter == 0:
                suffix = ""
            elif counter == 1:
                suffix = "_compressed"
            else:
                suffix = f"_compressed_{counter}"

            path = base.with_name(f"{base.stem}{suffix}{base.suffix}")

            try:
                with path.open("xb"):
                    pass
                return path
            except FileExistsError:
                counter += 1

    @staticmethod
    def verify_pdf(path, expected_pages):
        with fitz.open(str(path)) as doc:
            if not doc.is_pdf:
                raise ValueError("Output is not a valid PDF.")

            if doc.page_count != expected_pages:
                raise RuntimeError("Unexpected change in page count.")

            if doc.needs_pass:
                raise RuntimeError("Unable to verify encrypted output.")

    def create_candidate(self, source, temp):
        with fitz.open(str(source)) as doc:
            if not doc.is_pdf or doc.needs_pass:
                raise ValueError("Invalid or password-protected PDF.")

            pages = doc.page_count

            doc.save(
                str(temp),
                encryption=fitz.PDF_ENCRYPT_KEEP,
                **PROFILES[self.profile]
            )

        self.verify_pdf(temp, pages)

    def apply_size_guard(self, source, temp):
        original_size = source.stat().st_size
        compressed_size = temp.stat().st_size

        if self.size_guard and compressed_size >= original_size:
            shutil.copyfile(source, temp)
            return True

        return False

    def compress(self, source):
        source = Path(source)
        before = source.stat().st_size

        temp = self.create_temp_file()
        destination = None

        try:
            self.create_candidate(source, temp)
            original_kept = self.apply_size_guard(source, temp)
            after = temp.stat().st_size

            destination = self.reserve_destination(source.name)
            os.replace(temp, destination)

            return CompressionResult(
                source=source,
                destination=destination,
                before=before,
                after=after,
                original_kept=original_kept
            )

        except Exception:
            if destination is not None:
                destination.unlink(missing_ok=True)
            raise

        finally:
            temp.unlink(missing_ok=True)


def compress_pdf(source, folder, profile="standard", size_guard=True):
    return PDFCompressor(folder, profile, size_guard).compress(source)


# -------------------- COMMAND-LINE INPUT --------------------

def collect_files():
    files = []

    while True:
        raw = prompt_path("enter PDF path (ENTER to finish): ")

        if not raw:
            return files

        path = Path(raw).expanduser()

        if not path.is_file() or path.suffix.lower() != ".pdf":
            print("  [!] invalid PDF path.\n")
            continue

        path = path.resolve()

        if path in files:
            print("  [!] file already queued.\n")
            continue

        files.append(path)
        print(f"  [+] {path.name} ({format_size(path.stat().st_size)})\n")


def choose_output_folder():
    raw = prompt_path("destination folder: ")

    if not raw:
        return None

    folder = Path(raw).expanduser()
    folder.mkdir(parents=True, exist_ok=True)

    return folder.resolve()


def choose_profile():
    names = list(PROFILES)
    options = {str(i): name for i, name in enumerate(names, 1)}
    options.update({name: name for name in names})

    print("\n--- compression profiles ---")

    for i, name in enumerate(names, 1):
        print(f"{i} : {name:<8}  - {PROFILE_DESCRIPTIONS[name]}")

    while True:
        choice = input("profile [2]: ").strip().lower()

        if not choice:
            return "standard"

        if choice in options:
            return options[choice]

        print("Invalid compression profile.")


def choose_size_guard():
    while True:
        choice = input("smart size protection [Y/n]: ").strip().lower()

        if choice in ("", "y", "yes"):
            return True

        if choice in ("n", "no"):
            return False

        print("Enter Y or N.")


# -------------------- REPORTING --------------------

def print_queue(files):
    total = sum(path.stat().st_size for path in files)

    print("\n--- processing queue ---")

    for i, path in enumerate(files, 1):
        print(f"{i}. {path.name}")

    print(f"\n{len(files)} files | {format_size(total)}")


def print_result(result):
    status = "ORIGINAL KEPT" if result.original_kept else "SUCCESS"
    before = format_size(result.before)
    after = format_size(result.after)
    bar = compression_bar(result.before, result.after)

    print(f"  [{status}] {result.destination.name}")
    print(f"  {before} -> {after}")
    print(f"  [{bar}]")
    print(f"  savings: {result.savings:.1f}%")


def analyze_results(results):
    before = sum(result.before for result in results)
    after = sum(result.after for result in results)

    return {
        "before": before,
        "after": after,
        "originals": sum(result.original_kept for result in results),
        "savings": savings_percent(before, after),
        "saved_bytes": before - after
    }


def print_summary(results, errors):
    stats = analyze_results(results)
    border = "=" * 35

    print("\n" + border)
    print("         compression summary")
    print(border)

    rows = {
        "processed": len(results),
        "originals kept": stats["originals"],
        "failed": len(errors),
        "total before": format_size(stats["before"]),
        "total after": format_size(stats["after"]),
        "space saved": format_size(stats["saved_bytes"]),
        "compression": f"{stats['savings']:.1f}%"
    }

    for label, value in rows.items():
        print(f"{label:<15}: {value}")

    if errors:
        print("\n--- failed files ---")

        for path, error in errors:
            print(f"{path.name}: {error}")

    print(border)


# -------------------- BATCH PROCESSING --------------------

def process_batch(files, folder, profile, size_guard):
    compressor = PDFCompressor(folder, profile, size_guard)
    results = []
    errors = []

    for index, path in enumerate(files, 1):
        print(f"\n[{index}/{len(files)}] {path.name}")

        try:
            result = compressor.compress(path)
            results.append(result)
            print_result(result)

        except Exception as error:
            errors.append((path, str(error)))
            print(f"  [ERROR] {error}")

    return results, errors


# -------------------- MAIN PROGRAM --------------------

def main():
    print("--- CLI compressor ---\n")

    if fitz is None:
        print("Install PyMuPDF: pip install pymupdf")
        return 1

    files = collect_files()

    if not files:
        print("No PDF files queued.")
        return 0

    print_queue(files)

    try:
        folder = choose_output_folder()
    except OSError as error:
        print(f"Failed to create folder: {error}")
        return 1

    if folder is None:
        print("No output folder selected.")
        return 0

    profile = choose_profile()
    size_guard = choose_size_guard()

    print(f"\ncompressing using '{profile}' profile...")
    print(f"size protection: {'enabled' if size_guard else 'disabled'}")

    results, errors = process_batch(files, folder, profile, size_guard)

    print_summary(results, errors)
    print("\nAll processing complete!")

    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
