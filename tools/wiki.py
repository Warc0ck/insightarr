"""Check source guides and build two wiki trees locally. Never publish."""
import argparse
from collections import Counter
import html
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
HOME = DOCS / "index.md"
LINK = re.compile(r'(!?)\[([^\]\n]*)\]\(([^)\s]+)\)')
BULLET = re.compile(r'^- (\[[^\]]+\]\(([^)]+\.md)\))$', re.M)
HEAD = re.compile(r'^#{1,6} (.+)$', re.M)
PRIVATE = re.compile(r'ia_[\w-]{43}|-----BEGIN [A-Z ]*PRIVATE KEY|/Users/|https?://[^/\s]+@|\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b')
ROOT_FILES = [ROOT / f for f in ("README.md", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md")]
GUIDES = sorted(DOCS.rglob("*.md"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def slug(title):
    return re.sub(r'[^\w -]', '', title.lower()).replace(' ', '-')


def resolve(page, url):
    path, _, anchor = url.partition("#")
    dest = (page.parent / path).resolve() if path else page
    require(dest.is_relative_to(ROOT) and dest.is_file(), f"{page.name}: missing {url}")
    if anchor:
        require(anchor in {slug(h) for h in HEAD.findall(dest.read_text())},
                f"{page.name}: unknown fragment {url}")
    return dest, anchor


def check():
    index = HOME.read_text()
    order = [DOCS / name for _, name in BULLET.findall(index)]
    require(Counter(order + [HOME]) == Counter(GUIDES), "Index each guide exactly once")
    names = {p: ("Home" if p == HOME else p.stem.capitalize()) for p in GUIDES}
    require(len(set(names.values())) == len(names), "Duplicate wiki name")
    total = 0
    for page in GUIDES + ROOT_FILES:
        body = page.read_text()
        require(not PRIVATE.search(body), f"Review private values in {page.name}")
        require(body.count('](') == len(LINK.findall(body)), f"Unsupported link in {page.name}")
        for image, label, url in LINK.findall(body):
            if url.startswith(('https://', 'http://')):
                require(not image, f"Remote image in {page.name}")
                continue
            dest, _ = resolve(page, url)
            if page in names:
                require(dest in names or dest in ROOT_FILES or dest == ROOT / 'LICENSE'
                        or (dest.is_relative_to(DOCS) and dest.suffix in
                            {'.png', '.yaml', '.py', '.jsonl', '.http'}), f"Unexpected wiki file {dest}")
            if image or dest.suffix == ".png":
                require(label and dest.is_relative_to(DOCS / 'screenshots')
                        and dest.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), url)
            total += 1
    print(f"Checked {len(GUIDES)} guides and {total} local references")
    return order, names


def generate(site, repo, revision, order, names):
    parts = urlsplit(repo)
    require(parts.scheme == 'https' and parts.hostname and not parts.username and not parts.password
            and not parts.query and not parts.fragment and re.fullmatch(r'/[\w.-]+/[\w.-]+', parts.path)
            and not repo.endswith('.git'), "Expected an HTTPS repository URL without credentials")
    source = repo + ('/src/commit/' if site == 'gitea' else '/blob/') + revision + '/'
    raw = (repo + '/raw/commit/' if site == 'gitea' else
           'https://raw.githubusercontent.com' + parts.path + '/') + revision + '/'
    wiki = repo + '/wiki/'
    pages = {}
    sidebar = ['[Insightarr guides](index.md)']
    for line in HOME.read_text().splitlines():
        if line.startswith('## '):
            sidebar.extend(['', '**' + line[3:] + '**', ''])
        elif BULLET.fullmatch(line):
            sidebar.append(line)
    for page in [HOME, *order, None]:
        def convert(m):
            image, label, url = m.groups()
            if url.startswith(('https://', 'http://')):
                return m[0]
            target, anchor = resolve(page or HOME, url)
            if target in names:
                link = wiki + names[target]
            else:
                link = (raw if target.suffix == '.png' else source) + target.relative_to(ROOT).as_posix()
            return f"{image}[{label}]({link}" + (f"#{anchor}" if anchor else "") + ")"

        if page is None:
            name, body = "_Sidebar", "\n".join(sidebar)
        else:
            name, body = names[page], page.read_text().strip()
            if page != HOME:
                i = order.index(page)
                prefix = '../' if page.parent != DOCS else ''
                nav = [f'[All guides]({prefix}index.md)']
                for j, label in ((i-1, "Previous"), (i+1, "Next")):
                    if 0 <= j < len(order):
                        neighbor = order[j]
                        title = HEAD.search(neighbor.read_text())[1].split(' · ')[0]
                        nav.append(f"[{label} · {title}]({prefix}{neighbor.relative_to(DOCS)})")
                body = nav[0] + '\n\n' + body
                body += '\n\n---\n\n' + ' · '.join(nav)
            body += f'\n\n[Source · {revision[:10]}]({source}{page.relative_to(ROOT)})'
        pages[name] = LINK.sub(convert, body) + '\n'
    for name, body in pages.items():
        for image, _, url in LINK.findall(body):
            if url.startswith(wiki):
                dest, _, anchor = url[len(wiki):].partition('#')
                require(dest in pages and (not anchor or anchor in
                        {slug(h) for h in HEAD.findall(pages[dest])}), f"{name}: {url}")
            elif url.startswith((source, raw)):
                dest = url.removeprefix(source).removeprefix(raw).split('#')[0]
                require((ROOT / dest).is_file() and (not image or url.startswith(raw)), url)
    return pages, (wiki, source, raw)


def preview(folder, pages, prefixes):
    from markdown_it import MarkdownIt
    wiki, source, raw = prefixes
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    folder.mkdir()
    def rewrite(m):
        image, label, url = m.groups()
        if url.startswith(wiki):
            target, _, fragment = url[len(wiki):].partition('#')
            url = target + '.html' + ('#' + fragment if fragment else '')
        elif url.startswith((raw, source)):
            path = url.removeprefix(raw).removeprefix(source)
            if path.startswith("docs/") and not path.endswith(".md"):
                (folder / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, folder / path)
                url = path
        return f"{image}[{label}]({url})"

    def render(body):
        tokens = md.parse(LINK.sub(rewrite, body))
        for i, t in enumerate(tokens):
            if t.type == 'heading_open':
                t.attrSet('id', slug(tokens[i+1].content))
        return md.renderer.render(tokens, md.options, {})

    nav = render(pages['_Sidebar'])
    for name, body in pages.items():
        if name == '_Sidebar':
            continue
        template = (ROOT / 'tools' / 'preview.html').read_text()
        (folder / (name + '.html')).write_text(template.replace('{title}', html.escape(name))
                                              .replace('{navigation}', nav).replace('{page}', render(body)))


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--gitea')
    parser.add_argument('--github')
    parser.add_argument('--html', action='store_true')
    args = parser.parse_args()
    order, names = check()
    if args.out:
        require(args.gitea or args.github, 'Supply at least one repository URL')
        require(not args.html or args.github, 'HTML preview requires --github')
        require(not args.out.resolve().is_relative_to(ROOT), 'Build outside the source tree')
        require(not git('status', '--porcelain'), 'Commit reviewed changes before generating')
        revision = git('rev-parse', 'HEAD')
        args.out.mkdir()
    else:
        revision = '0' * 40
    for site, repo in [('gitea', args.gitea), ('github', args.github)]:
        if args.out and not repo:
            continue
        pages, prefixes = generate(site, repo or 'https://example.org/team/project', revision, order, names)
        if args.out:
            target = args.out / site
            target.mkdir()
            for name, body in pages.items():
                (target / (name + '.md')).write_text(body)
            if site == 'github' and args.html:
                preview(args.out / 'preview', pages, prefixes)
        print(f'{site}: {len(pages)} files including navigation')


if __name__ == '__main__':
    main()
