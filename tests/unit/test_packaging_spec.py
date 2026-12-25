"""PyInstaller-спек должен хотя бы исполняться со стабами PyInstaller.

Регрессия релиза v1.0.0a2: ``datas`` ссылался на необъявленный ``FONTS_DIR``,
и Windows-сборка падала на ``exec`` спека уже после тега. Этот тест гоняет
спек в CI (unit-job), где PyInstaller не установлен, — стабы принимают любые
аргументы, поэтому NameError/отсутствующие файлы всплывают здесь, а не на
релизной сборке. Плюс проверяем, что пути из ``datas`` существуют на диске.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "packaging" / "book_analyzer.spec"

_analysis_datas: list = []


class _Stub:
    """Принимает любые аргументы PyInstaller-классов, отдаёт нужные поля."""

    def __init__(self, *args, **kwargs):
        self.pure = []
        self.scripts = []
        self.binaries = []
        self.zipfiles = []
        self.datas = kwargs.get("datas", [])
        if self.datas:
            _analysis_datas.extend(self.datas)


def _exec_spec() -> None:
    _analysis_datas.clear()
    namespace = {
        "__name__": "__spec_under_test__",
        "SPECPATH": str(SPEC.parent),
        "Analysis": _Stub,
        "PYZ": _Stub,
        "EXE": _Stub,
        "COLLECT": _Stub,
    }
    code = compile(SPEC.read_text(encoding="utf-8"), str(SPEC), "exec")
    exec(code, namespace)  # noqa: S102 -- спек собственный, PyInstaller его и exec'ит


def test_spec_executes_and_datas_paths_exist():
    _exec_spec()
    assert _analysis_datas, "spec не передал datas в Analysis"
    for source, _dest in _analysis_datas:
        assert Path(source).exists(), f"datas source отсутствует: {source}"


def test_spec_bundles_fonts_and_license():
    _exec_spec()
    by_dest = {dest: source for source, dest in _analysis_datas}
    fonts_dir = Path(by_dest["book_analyzer/assets/fonts"])
    ttf = sorted(fonts_dir.glob("*.ttf"))
    assert len(ttf) >= 6, f"шрифты потерялись из спека: {ttf}"
    assert Path(by_dest["."]).name == "LICENSE"
