import re
from pathlib import Path

from conftest import AS_OF, resp, vendor

from vendor_risk.cli import main
from vendor_risk.engine import run
from vendor_risk.report.html import embed_json, render_html
from vendor_risk.report.memo import md, vendor_memo

EVIL = '</script><img src=x onerror=alert(1)>'
ROOT = Path(__file__).resolve().parents[1]


def test_embed_json_has_no_raw_angle_brackets():
    s = embed_json({"x": EVIL + "&"})
    assert "<" not in s and ">" not in s and "&" not in s


def test_html_escapes_vendor_text_and_has_no_external_urls(cfg, questions):
    v = vendor("V1", name=EVIL, owner="=cmd|' /C calc'!A0")
    r = [resp(q.qid, "no", vendor="V1", notes=EVIL) for q in questions]
    html = render_html(run([v], r, [], questions, cfg, AS_OF))
    assert EVIL not in html
    assert html.count("</script>") == 1
    assert not re.search(r"https?://", html)
    assert "prefers-color-scheme: dark" in html and 'data-theme="dark"' in html


def test_memo_escapes_markdown(cfg, questions):
    v = vendor("V1", name="Evil | <b>co</b>")
    res = run([v], [resp("AC-01", "no", vendor="V1")], [], questions, cfg, AS_OF)
    text = vendor_memo(res["vendors"][0], res["findings"], [], res["calendar"][0], AS_OF)
    assert "<b>" not in text and "Evil \\| \\<b\\>co\\</b\\>" in text
    assert md("a\nb|c") == "a b\\|c"


def test_cli_generate_and_report(tmp_path, capsys):
    data = tmp_path / "data"
    assert main(["generate", "--out", str(data), "--vendors", "15", "--seed", "3", "--truth"]) == 0
    for name in ("inventory.csv", "responses.csv", "exceptions.csv", "scenario_truth.json"):
        assert (data / name).is_file()
    common = ["--inventory", str(data / "inventory.csv"), "--responses", str(data / "responses.csv"),
              "--exceptions", str(data / "exceptions.csv"), "--as-of", "2026-11-30"]
    out = tmp_path / "out"
    assert main(["tier", "--inventory", str(data / "inventory.csv"), "--out", str(out / "tiers.csv")]) == 0
    assert main(["score", *common, "--out", str(out)]) == 0
    assert main(["calendar", *common]) == 0
    assert main(["report", *common, "--out", str(out), "--memos", "5"]) == 0
    for name in ("vendors.csv", "findings.csv", "calendar.csv", "exceptions.csv", "history.csv", "results.json",
                 "report.html", "tiers.csv"):
        assert (out / name).is_file(), name
    assert len(list((out / "memos").glob("*.md"))) == 5
    assert "Reviews as of 2026-11-30" in capsys.readouterr().out


def test_cli_reports_bad_input(tmp_path, capsys):
    p = tmp_path / "inv.csv"
    p.write_text("vendor_id,data_types\nV1,top-secret\n", encoding="utf-8")
    assert main(["tier", "--inventory", str(p)]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_eval_small(tmp_path):
    assert main(["eval", "--trials", "200", "--vendors", "60", "--out", str(tmp_path)]) == 0
    assert (tmp_path / "eval.md").read_text(encoding="utf-8").startswith("## Property checks")


def test_repo_has_no_em_dashes():
    dash = chr(0x2014)
    bad = []
    for p in ROOT.rglob("*"):
        text_file = p.is_file() and p.suffix in {".py", ".md", ".toml", ".html", ".yml", ".csv", ".txt", ".cfg"}
        if text_file and ".venv" not in p.parts and dash in p.read_text(encoding="utf-8", errors="ignore"):
            bad.append(str(p))
    assert not bad, bad
