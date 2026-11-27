import ast
import base64
import hashlib
import io
import json
import tokenize
import zipfile
from pathlib import Path

import nbformat


def test_notebook_is_valid_and_matches_source():
    root = Path(__file__).resolve().parents[1]
    notebook = nbformat.read(root / "notebooks/office-climate-analysis.ipynb", as_version=4)
    nbformat.validate(notebook)
    literals = {}
    for cell in notebook.cells:
        if cell.cell_type != "code":
            continue
        compile(cell.source, "notebook", "exec")
        assert not [
            x
            for x in tokenize.generate_tokens(io.StringIO(cell.source).readline)
            if x.type == tokenize.COMMENT
        ]
        for statement in ast.parse(cell.source).body:
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant):
                for target in statement.targets:
                    if isinstance(target, ast.Name):
                        literals[target.id] = statement.value.value
    wheel = base64.b64decode(literals["wheel_base64"])
    assert hashlib.sha256(wheel).hexdigest() == literals["wheel_sha256"]
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        for source in (root / "office_climate").rglob("*.py"):
            assert archive.read(source.relative_to(root).as_posix()) == source.read_bytes(), source
    assert "userdata.get" in notebook.cells[3].source
    assert "private_key" not in json.dumps(notebook.metadata)
