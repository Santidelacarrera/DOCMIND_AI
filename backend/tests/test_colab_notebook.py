"""notebooks/documind_modelos_colab.ipynb runs on the owner's Colab account, never in CI, so what can break it
silently is checked here: its format, that it carries no outputs or secrets, and that every option, path,
setting and model it names exists in this repository."""

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
NOTEBOOK = REPO / "notebooks" / "documind_modelos_colab.ipynb"
# Options of programs that are not ours (git, uv, curl, nvidia-smi, tar).
FOREIGN_OPTIONS = {
    "--quiet", "--no-checkout", "--detach", "--oneline", "--python", "--require-hashes", "--query-gpu", "--format",
    "--fail", "--silent", "--show-error", "--location", "--output", "--zstd",
}
SECRETS = re.compile(
    r"AIza[\w-]{20}|\bsk-[\w-]{16}|\bhf_\w{16}|\bgh[pousr]_\w{16}|\bAKIA[A-Z0-9]{12}|-----BEGIN|\bya29\.")


@pytest.fixture(scope="module")
def notebook() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def tree(notebook: dict[str, Any]) -> ast.Module:
    # Plain Python on purpose (no ! or %): it can be parsed here.
    return ast.parse("\n\n".join("".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code"))


def _strings(tree: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def _assigned(tree: ast.Module, name: str) -> Any:
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not assigned in the notebook")


def test_it_is_a_valid_notebook_without_outputs(notebook: dict[str, Any]) -> None:
    assert notebook["nbformat"] == 4 and notebook["nbformat_minor"] >= 5
    assert notebook["metadata"]["kernelspec"]["name"] == "python3"
    ids = [cell["id"] for cell in notebook["cells"]]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[\w-]{1,64}", i) for i in ids)
    for cell in notebook["cells"]:
        assert isinstance(cell["metadata"], dict) and all(isinstance(line, str) for line in cell["source"])
        if cell["cell_type"] == "code":
            assert cell["outputs"] == [] and cell["execution_count"] is None
        else:
            assert cell["cell_type"] == "markdown" and not {"outputs", "execution_count"} & set(cell)


def test_it_has_no_secrets_and_asks_for_none(notebook: dict[str, Any], tree: ast.Module) -> None:
    assert not SECRETS.search(json.dumps(notebook, ensure_ascii=False))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {"getpass", "input", "userdata", "drive", "upload", "authenticate_user"}
    keys = {k.value: v for d in ast.walk(tree) if isinstance(d, ast.Dict)
            for k, v in zip(d.keys, d.values, strict=True) if isinstance(k, ast.Constant)}
    assert [k for k in keys if str(k).endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))] == ["GEMINI_API_KEY"]
    assert ast.literal_eval(keys["GEMINI_API_KEY"]) == "sin-clave"  # the local server ignores it


def test_the_code_version_is_pinned(tree: ast.Module) -> None:
    commit = _assigned(tree, "COMMIT")
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert set(commit) != {"0"}, "COMMIT must be a commit of main that has scripts/compare_models.py"
    assert set(_assigned(tree, "REPOSITORIO").split("/")) >= {"github.com", "DOCMIND_AI.git"}


def test_every_option_it_uses_exists(tree: ast.Module, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("qdrant_client")
    from app.evaluation import __main__ as extraction
    from app.evaluation import rag
    from tests.test_compare_models import cm

    known = set(FOREIGN_OPTIONS)
    helps = {}
    for name, main, args in (("rag", rag.main, []), ("extraction", extraction.main, []),
                             ("threshold", cm.main, ["threshold"]), ("report", cm.main, ["report"]),
                             ("check-corpus", cm.main, ["check-corpus"])):
        with pytest.raises(SystemExit) as stop:
            main([*args, "--help"])
        assert stop.value.code == 0
        helps[name] = capsys.readouterr().out
        known |= set(re.findall(r"--[a-z][\w-]*", helps[name]))
    used = {match.group() for s in _strings(tree) if (match := re.match(r"--[a-z][\w-]*", s))}
    assert used >= {"--embedder", "--min-similarity", "--rerank-model", "--provider"}
    assert used <= known, used - known
    for option in ("--embedder", "--model", "--corpus", "--output-dir", "--retrieval", "--min-similarity", "--rerank-model"):
        assert option in helps["rag"]
    corpora = _assigned(tree, "CORPUS")
    assert set(corpora) == set(cm.CORPORA)
    assert all(options in ([], ["--retrieval", "hybrid"]) for options in corpora.values())


def test_every_path_module_and_setting_it_names_exists(tree: ast.Module) -> None:
    from app.core import Settings

    strings = _strings(tree)
    paths = {s for s in strings if re.fullmatch(r"(scripts/)?[\w-]+\.(py|txt)", s)} - {"gpu.txt", "modelo.txt", "version.txt"}
    assert paths == {"scripts/compare_models.py", "scripts/fetch_models.py", "requirements-lock.txt"}
    assert all((BACKEND / path).is_file() for path in paths)
    assert {"app.evaluation", "app.evaluation.rag"} <= strings
    variables = {s for s in strings if re.fullmatch(r"(EMBEDDING|RERANK|GEMINI|OPENAI)_[A-Z_]+", s)}
    assert {"EMBEDDING_CACHE_DIR", "GEMINI_BASE_URL"} <= variables
    assert {v.lower() for v in variables} <= set(Settings.model_fields)


def test_every_model_is_one_the_code_can_load(tree: ast.Module) -> None:
    pytest.importorskip("fastembed")
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    from app.core import Settings

    embeddings, rerankers = _assigned(tree, "EMBEDDINGS"), _assigned(tree, "REORDENADORES")
    assert embeddings["actual"] == Settings.model_fields["embedding_model"].default
    assert rerankers["actual"] is Settings.model_fields["rerank_model"].default
    commercial = {"apache-2.0", "mit"}
    for wanted, library in ((embeddings, TextEmbedding), (rerankers, TextCrossEncoder)):
        licenses = {m["model"]: m["license"] for m in library.list_supported_models()}
        assert {licenses.get(model) for model in wanted.values() if model} <= commercial
