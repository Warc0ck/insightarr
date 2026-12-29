"""Read-only release consistency checks. Never publish or contact a service."""
import ast
import json
from pathlib import Path
import re
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
def read(name):
    return (root/name).read_text(encoding="utf-8")

version = next(ast.literal_eval(n.value) for n in ast.parse(read("app/__init__.py")).body
               if isinstance(n,ast.Assign) and n.targets[0].id=="VERSION")
assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version)
for name in ("package.json","package-lock.json"):
    data=json.loads(read("web/"+name))
    assert data["version"]==version
    if "packages" in data:
        assert data["packages"][""]["version"]==version
assert "Insightarr "+version in read("web/main.tsx")
assert "Offline guide · "+version in read("web/HistoryHelp.tsx")
assert "**"+version+"**" in read("README.md")
assert read("LICENSE").startswith("MIT License")
assert "Lucide" in read("THIRD_PARTY_NOTICES.md")
assert "## "+version in read("CHANGELOG.md")
for route in ("status","services","alerts","activity","statistics","scheduling/status","health"):
    path="/api/v1/"+route
    assert path in read("docs/api.md") and f'@router.get("{path}")' in read("app/external.py")
# Keep the development-only checks in the development checkout.
if (root/".gitea").is_dir():
    assert "### "+version in read("ROADMAP.md")
    assert "Offline guide · "+version in read("tests/dashboard060.cjs")
    for name in ("bug_report","feature_request"):
        assert read(".gitea/ISSUE_TEMPLATE/"+name+".md").startswith("---")
for name in ("compose.yaml","Dockerfile"):
    assert "docker.sock" not in read(name)
for path in [root/"SECURITY.md",root/"CONTRIBUTING.md",root/"CHANGELOG.md",*sorted((root/"docs").rglob("*.md"))]:
    body=path.read_text()
    for link in re.findall(r'\]\(([^ )]+)\)',body):
        target=link.split("#")[0]
        if target and "://" not in target and not target.startswith("mailto:"):
            assert (path.parent/target).is_file(), (path.name,target)
    assert not re.search(r'ia_[A-Za-z0-9_-]{43}|-----BEGIN [A-Z ]*PRIVATE KEY-----',body),path.name
subprocess.run([sys.executable, str(root / "tools/wiki.py")], check=True)
print("PASS",version,"client, API, guide links, notices and deployment boundaries")
