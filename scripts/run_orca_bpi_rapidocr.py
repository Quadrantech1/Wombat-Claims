import argparse
import json
import os
import sys
from pathlib import Path

from IPython.core.interactiveshell import InteractiveShell


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute the local ORCA BPI RapidOCR notebook.")
    parser.add_argument("--notebook", required=True, type=Path)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()

    notebook_path = args.notebook.resolve()
    input_directory = args.input_dir.resolve()
    output_directory = args.output_dir.resolve()
    if not notebook_path.is_file():
        raise FileNotFoundError(f"ORCA BPI notebook was not found: {notebook_path}")
    if not input_directory.is_dir():
        raise NotADirectoryError(f"ORCA BPI input directory was not found: {input_directory}")

    os.environ["ORCA_BPI_INPUT_DIR"] = str(input_directory)
    os.environ["ORCA_BPI_OUTPUT_DIR"] = str(output_directory)
    sys.path.insert(0, str(notebook_path.parent))

    notebook = json.loads(notebook_path.read_text(encoding="utf-8"))
    if notebook.get("nbformat") != 4 or not isinstance(notebook.get("cells"), list):
        raise ValueError(f"Unsupported notebook format: {notebook_path}")

    shell = InteractiveShell.instance()
    for index, cell in enumerate(notebook["cells"]):
        if cell.get("cell_type") != "code":
            continue
        source = "".join(cell.get("source", []))
        if not source.strip():
            continue
        result = shell.run_cell(source, store_history=False, silent=True)
        error = result.error_before_exec or result.error_in_exec
        if error is not None:
            raise RuntimeError(f"Notebook cell {index} failed: {error}") from error


if __name__ == "__main__":
    main()
