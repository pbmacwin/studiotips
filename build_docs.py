#!/usr/bin/env python3
"""Build a dependency-free, static documentation site from the original HTML."""

from __future__ import annotations

import html
import json
import os
import re
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "modern"
MANIFEST_PATH = OUTPUT / ".build-manifest.json"
SKIP_DIRS = {".git", ".venv", "modern", "site-novo", "node_modules", "__pycache__"}
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
P_BLOCK_STARTERS = {
    "address", "article", "aside", "blockquote", "div", "dl", "fieldset",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "ol",
    "p", "pre", "table", "ul",
}
DECORATIVE_LABELS = {"note", "tip", "warning"}
DOWNLOAD_SUFFIXES = {".dmg", ".exe", ".gz", ".msi", ".sit", ".sitx", ".tar", ".zip"}
PRESENTATION_ATTRS = {
    "align", "background", "bgcolor", "border", "cellpadding", "cellspacing",
    "color", "face", "height", "hspace", "nowrap", "size", "valign", "vspace",
    "width",
}
KNOWN_SEMANTIC_CLASSES = {"code", "nav", "omcomment", "footer"}
TOKEN_RE = re.compile(r"[\w$#@.%]+|[^\s\w]", re.UNICODE)
SLUG_RE = re.compile(r"[^a-z0-9]+")
TEXT_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt",
    "fieldset", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ol",
    "p", "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "ul",
}


class Node:
    def __init__(
        self,
        tag: str,
        attrs: dict[str, str] | None = None,
        children: list[Node | str] | None = None,
    ) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children = children or []


class DocumentParser(HTMLParser):
    """Small forgiving tree builder for the legacy, mostly well-formed corpus."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]

    def _close_open(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in P_BLOCK_STARTERS:
            self._close_open("p")
        if tag == "li":
            self._close_open("li")
        if tag == "a":
            self._close_open("a")
        node = Node(tag, {key.lower(): value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag.lower(), {key.lower(): value or "" for key, value in attrs})
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        self._close_open(tag.lower())

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(data)


def walk(node: Node):
    yield node
    for child in node.children:
        if isinstance(child, Node):
            yield from walk(child)


def node_text(node: Node) -> str:
    return "".join(
        child if isinstance(child, str) else node_text(child)
        for child in node.children
        if not isinstance(child, Node) or child.tag not in {"script", "style"}
    )


def first_tag(node: Node, tag: str) -> Node | None:
    return next((item for item in walk(node) if item.tag == tag), None)


def slugify(value: str) -> str:
    normalized = value.casefold()
    normalized = "".join(
        char for char in unicodedata.normalize("NFKD", normalized)
        if not unicodedata.combining(char)
    )
    return SLUG_RE.sub("-", normalized).strip("-") or "section"


def number_prefix(value: str) -> tuple[int, str]:
    match = re.match(r"^(\d+)", value)
    return (int(match.group(1)), value.casefold()) if match else (10**9, value.casefold())


def readable_name(value: str) -> str:
    value = re.sub(r"^\d+[_-]*", "", value)
    value = re.sub(r"[_-]+", " ", value).strip()
    return value.title() or value


def page_title(document: Node, source: Path) -> str:
    title = first_tag(document, "title")
    if title:
        text = re.sub(r"\s+", " ", node_text(title)).strip()
        text = re.sub(r"^StudioTips\s*[-:|]\s*", "", text, flags=re.IGNORECASE)
        if text:
            return text
    body = first_tag(document, "body") or document
    for heading in walk(body):
        if heading.tag in {"h1", "h2", "h3"}:
            return re.sub(r"\s+", " ", node_text(heading)).strip()
    return readable_name(source.stem)


def source_files() -> list[Path]:
    files = []
    for current, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(
            (name for name in dirs if name not in SKIP_DIRS and not name.startswith(".")),
            key=number_prefix,
        )
        current_path = Path(current)
        for name in names:
            if name.lower().endswith(".html") and not (
                current_path == ROOT and name.casefold() == "index.html"
            ):
                files.append(current_path / name)
    return sorted(
        files,
        key=lambda path: (
            tuple(number_prefix(part) for part in path.relative_to(ROOT).parts[:-1]),
            number_prefix(path.name),
            path.as_posix().casefold(),
        ),
    )


def relative_source(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def source_document(source: Path) -> tuple[Node, Node]:
    text = source.read_text(encoding="utf-8-sig")
    parser = DocumentParser()
    parser.feed(text)
    parser.close()
    body = first_tag(parser.root, "body")
    if body is None:
        raise ValueError(f"No <body> found in {relative_source(source)}")
    embedded_markup = "".join(
        child if isinstance(child, str) else node_text(child)
        for child in body.children
    ).lstrip()
    if re.match(r"<\?xml\b|<!doctype\s+html\b|<html\b", embedded_markup, re.IGNORECASE):
        embedded_parser = DocumentParser()
        embedded_parser.feed(embedded_markup)
        embedded_parser.close()
        embedded_body = first_tag(embedded_parser.root, "body")
        if embedded_body is not None:
            return embedded_parser.root, embedded_body
    return parser.root, body


def body_text(body: Node) -> str:
    parts = []
    def collect(node: Node) -> None:
        if node.tag in {"script", "style"}:
            return
        is_block = node.tag in TEXT_BLOCK_TAGS
        if is_block:
            parts.append("\n")
        if node.tag == "img":
            alt = node.attrs.get("alt", "")
            if alt:
                parts.append(alt)
            if is_block:
                parts.append("\n")
            return
        if node.tag == "br":
            parts.append("\n")
            return
        for child in node.children:
            if isinstance(child, str):
                parts.append(child)
            else:
                collect(child)
        if is_block:
            parts.append("\n")
    collect(body)
    return "".join(parts)


def find_image_nodes(body: Node) -> list[Node]:
    return [node for node in walk(body) if node.tag == "img"]


def set_attr(node: Node, key: str, value: str) -> None:
    node.attrs[key] = value


def first_heading_descendant(node: Node) -> Node | None:
    return next(
        (item for item in walk(node) if item is not node and item.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}),
        None,
    )


def prepare_headings(body: Node, duplicate_ids: list[dict[str, str]]) -> list[dict[str, object]]:
    heading_tags = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def attach_legacy_names(node: Node, parent: Node | None = None) -> None:
        if node.tag == "a" and node.attrs.get("name"):
            heading = parent if parent and parent.tag in heading_tags else first_heading_descendant(node)
            if heading:
                old_name = node.attrs["name"]
                heading.attrs.setdefault("id", old_name)
                heading.attrs.setdefault("name", old_name)
                node.attrs["_anchor_only"] = "true"
        for child in node.children:
            if isinstance(child, Node):
                attach_legacy_names(child, node)

    attach_legacy_names(body)

    used: set[str] = set()
    headings = []
    for node in walk(body):
        if node.tag not in {"h2", "h3", "h4", "h5", "h6"}:
            continue
        base = node.attrs.get("id") or node.attrs.get("name") or slugify(node_text(node))
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}-{suffix}"
            suffix += 1
        if candidate != base:
            duplicate_ids.append({"id": base, "replacement": candidate})
        base = candidate
        used.add(base)
        node.attrs["id"] = base
        if node.tag in {"h2", "h3"}:
            headings.append(
                {"level": int(node.tag[1]), "id": base, "text": re.sub(r"\s+", " ", node_text(node)).strip()}
            )
    return headings


def module_info(source: Path) -> tuple[str, str]:
    relative = source.relative_to(ROOT)
    if len(relative.parts) == 1:
        return "Home", ""
    folder = relative.parts[0]
    return readable_name(folder), folder


def collect_pages(paths: list[Path]) -> list[dict[str, object]]:
    pages = []
    for source in paths:
        document, body = source_document(source)
        title = page_title(document, source)
        module, module_dir = module_info(source)
        pages.append(
            {
                "source": source,
                "path": relative_source(source),
                "title": title,
                "module": module,
                "module_dir": module_dir,
                "body": body,
                "body_text": body_text(body),
                "headings": [],
            }
        )
    return pages


def build_link_map(pages: list[dict[str, object]]) -> tuple[dict[str, list[dict[str, object]]], dict[str, dict[str, object]]]:
    alias_map: dict[str, list[dict[str, object]]] = {}
    source_map = {str(page["path"]).casefold(): page for page in pages}

    def add_alias(alias: str, page: dict[str, object]) -> None:
        normalized = slugify(alias).replace("-", "")
        if normalized:
            alias_map.setdefault(normalized, [])
            if page not in alias_map[normalized]:
                alias_map[normalized].append(page)

    for page in pages:
        source = page["source"]
        relative = PurePosixPath(str(page["path"]))
        add_alias(source.stem, page)
        add_alias(str(page["title"]), page)
        add_alias(readable_name(source.stem), page)
        add_alias(re.sub(r"^\d+[_-]*", "", source.stem), page)
        if relative.parent != PurePosixPath("."):
            module_clean = re.sub(r"^\d+[_-]*", "", relative.parent.name)
            add_alias(f"{module_clean}{source.stem}", page)
    return alias_map, source_map


def module_page(pages: list[dict[str, object]], folder_slug: str) -> dict[str, object] | None:
    folder_slug = re.sub(r"^\d+[_-]*", "", folder_slug)
    folder_normalized = slugify(folder_slug).replace("-", "")
    for page in pages:
        module_dir = str(page["module_dir"])
        if module_dir and slugify(re.sub(r"^\d+[_-]*", "", module_dir)).replace("-", "") == folder_normalized:
            stem = Path(str(page["path"])).stem
            if re.search(r"(?:^|_)0_.*all_contents$", stem, flags=re.IGNORECASE):
                return page
    return None


def resolve_internal_target(
    href: str,
    source_page: dict[str, object],
    pages: list[dict[str, object]],
    alias_map: dict[str, list[dict[str, object]]],
    source_map: dict[str, dict[str, object]],
) -> dict[str, object] | None:
    parts = urlsplit(href)
    if parts.scheme or parts.netloc:
        host = (parts.hostname or "").casefold()
        if host not in {"studiotips.net", "www.studiotips.net"} or "/docs/tips/" not in parts.path.casefold():
            return None
        legacy_path = unquote(parts.path).replace("\\", "/")
        leaf = PurePosixPath(legacy_path).name
        if leaf.casefold() in {"index.html", "all.html"}:
            folder_slug = PurePosixPath(legacy_path).parent.name
            if folder_slug.casefold() in {"tips", ""}:
                return source_map.get("0_table_of_contents.html")
            return module_page(pages, folder_slug)
        alias = slugify(PurePosixPath(leaf).stem).replace("-", "")
        candidates = alias_map.get(alias, [])
        if not candidates:
            return None
        current_module = str(source_page["module_dir"])
        same_module = [candidate for candidate in candidates if candidate["module_dir"] == current_module]
        return same_module[0] if len(same_module) == 1 else candidates[0] if len(candidates) == 1 else None

    if not parts.path:
        return source_page
    decoded_path = unquote(parts.path).replace("\\", "/")
    if PurePosixPath(decoded_path).name.casefold() == "index.html":
        if decoded_path.startswith("../"):
            return source_map.get("0_table_of_contents.html")
        if decoded_path.casefold() == "index.html":
            module_dir = str(source_page["module_dir"])
            if module_dir:
                return module_page(pages, module_dir)
    current_source = Path(str(source_page["source"]))
    candidate_path = (current_source.parent / decoded_path).resolve()
    try:
        candidate_rel = candidate_path.relative_to(ROOT).as_posix().casefold()
    except ValueError:
        candidate_rel = ""
    if candidate_rel and candidate_rel in source_map:
        return source_map[candidate_rel]
    if decoded_path.startswith("/"):
        alias = slugify(PurePosixPath(decoded_path).stem).replace("-", "")
        candidates = alias_map.get(alias, [])
        if len(candidates) == 1:
            return candidates[0]
    return None


def rel_url(from_path: Path, to_path: Path) -> str:
    return Path(os.path.relpath(to_path, from_path.parent)).as_posix()


def text_for_code(node: Node) -> str:
    output = []
    def visit(current: Node) -> None:
        if current.tag == "br":
            output.append("\n")
            return
        if current.tag == "img":
            output.append(current.attrs.get("alt", ""))
            return
        for child in current.children:
            if isinstance(child, str):
                output.append(child)
            else:
                visit(child)
    visit(node)
    return "".join(output).replace("\u00a0", " ")


def clean_attrs(node: Node, source_page: dict[str, object], context: dict[str, object]) -> str:
    attrs = []
    for key, value in node.attrs.items():
        if key.startswith("_") or key.startswith("on") or key in PRESENTATION_ATTRS:
            continue
        if node.tag == "div" and key == "id" and value.casefold() == "container":
            continue
        if key == "style" or key.startswith("data-") or key in {"xmlns", "xml:lang"}:
            continue
        if key == "class":
            classes = [item for item in value.split() if item in KNOWN_SEMANTIC_CLASSES]
            if classes:
                value = " ".join(classes)
            else:
                continue
        if key == "href":
            target_page = resolve_internal_target(
                value,
                source_page,
                context["pages"],
                context["alias_map"],
                context["source_map"],
            )
            parts = urlsplit(value)
            if target_page is not None:
                destination = OUTPUT / str(target_page["path"])
                relative_href = rel_url(context["destination"], destination)
                value = urlunsplit(("", "", relative_href, parts.query, parts.fragment))
            elif (parts.scheme or parts.netloc) and (parts.hostname or "").casefold() in {
                "studiotips.net", "www.studiotips.net"
            } and "/docs/tips/" in parts.path.casefold():
                context["unresolved_links"].append(
                    {"source": source_page["path"], "href": value}
                )
            elif not parts.scheme and not parts.netloc and parts.path:
                local = (Path(str(source_page["source"])).parent / unquote(parts.path)).resolve()
                suffix = local.suffix.casefold()
                if suffix in DOWNLOAD_SUFFIXES and not local.exists():
                    context["dead_downloads"].append(
                        {"source": source_page["path"], "href": value, "text": node_text(node)}
                    )
                    return ""
                if suffix == ".html" and not local.exists():
                    context["unresolved_links"].append(
                        {"source": source_page["path"], "href": value}
                    )
        if key == "target" and value == "_blank":
            attrs.append('target="_blank"')
            continue
        if key == "rel":
            value = " ".join(part for part in value.split() if part in {"noopener", "noreferrer"})
            if not value:
                continue
        attrs.append(f'{key}="{html.escape(value, quote=True)}"')
    return (" " + " ".join(attrs)) if attrs else ""


def render_node(node: Node, source_page: dict[str, object], context: dict[str, object]) -> str:
    tag = node.tag
    if tag in {"#document", "head", "script", "style", "meta", "title", "link"}:
        return ""
    if tag in {"font", "center", "basefont"}:
        return render_children(node, source_page, context)
    if tag == "a" and node.attrs.get("_anchor_only") == "true":
        return render_children(node, source_page, context)
    if tag == "img":
        alt = node.attrs.get("alt", "")
        if alt.casefold().strip() in DECORATIVE_LABELS:
            return ""
        src = node.attrs.get("src", "")
        context["image_count"] += 1
        if src.casefold() in {"data:,", "data:"}:
            context["image_errors"].append(
                {"source": source_page["path"], "alt": alt, "src": src, "reason": "empty data URI"}
            )
        if not alt:
            node.attrs["alt"] = ""
        return f"<img{clean_attrs(node, source_page, context)}>"
    if tag == "div" and "image_sideline" in node.attrs.get("class", "").split():
        return render_callout(node, source_page, context)
    if tag == "p" and "code" in node.attrs.get("class", "").split():
        code = html.escape(text_for_code(node), quote=False)
        return f'<pre class="code-block"><code>{code}</code></pre>'
    if tag == "pre":
        code = html.escape(text_for_code(node), quote=False)
        return f'<pre class="code-block"><code>{code}</code></pre>'
    if tag == "table":
        return f'<div class="table-scroll"><table{clean_attrs(node, source_page, context)}>{render_children(node, source_page, context)}</table></div>'
    if tag == "span" and "code" in node.attrs.get("class", "").split():
        return f"<code>{render_children(node, source_page, context)}</code>"
    if tag == "span" and "nav" in node.attrs.get("class", "").split():
        return f"<strong>{render_children(node, source_page, context)}</strong>"
    if tag == "a" and node.attrs.get("name") and "_anchor_only" not in node.attrs:
        if node.attrs["name"] in context.get("heading_ids", set()):
            return render_children(node, source_page, context)
        attrs = dict(node.attrs)
        attrs.setdefault("id", attrs["name"])
        anchor_attrs = clean_attrs(Node("span", attrs), source_page, context)
        return f"<span{anchor_attrs}></span>{render_children(node, source_page, context)}"
    if tag in {"h2", "h3", "h4", "h5", "h6"} and not node.attrs.get("id"):
        node.attrs["id"] = slugify(node_text(node))
    if tag == "html" or tag == "body":
        return render_children(node, source_page, context)
    if tag == "a" and node.attrs.get("href"):
        dead_count = len(context["dead_downloads"])
        attrs = clean_attrs(node, source_page, context)
        if len(context["dead_downloads"]) > dead_count:
            return render_children(node, source_page, context)
        return f"<a{attrs}>{render_children(node, source_page, context)}</a>"
    attrs = clean_attrs(node, source_page, context)
    if tag in VOID_TAGS:
        return f"<{tag}{attrs}>"
    if tag == "#text":
        return html.escape(node_text(node), quote=False)
    return f"<{tag}{attrs}>{render_children(node, source_page, context)}</{tag}>"


def render_children(node: Node, source_page: dict[str, object], context: dict[str, object]) -> str:
    output = []
    for child in node.children:
        if isinstance(child, str):
            output.append(html.escape(child, quote=False))
        else:
            output.append(render_node(child, source_page, context))
    return "".join(output)


def render_callout(node: Node, source_page: dict[str, object], context: dict[str, object]) -> str:
    image = next((item for item in walk(node) if item.tag == "img"), None)
    label = image.attrs.get("alt", "note").strip() if image else "note"
    kind = label.casefold() if label.casefold() in DECORATIVE_LABELS else "note"
    context["decorative_icons"] += 1 if image else 0
    content = []
    for child in node.children:
        if isinstance(child, Node) and child.tag == "img":
            continue
        content.append(
            html.escape(child, quote=False)
            if isinstance(child, str)
            else render_node(child, source_page, context)
        )
    title = html.escape(label.title())
    return (
        f'<aside class="callout callout-{kind}" aria-label="{title}">'
        f'<p class="callout-title">{title}</p>\n{"".join(content)}</aside>'
    )


def page_text_from_html(markup: str) -> str:
    parser = DocumentParser()
    parser.feed(markup)
    parser.close()
    article = next((node for node in walk(parser.root) if node.attrs.get("class") == "doc-content"), None)
    return body_text(article) if article else ""


def token_counts(text: str) -> Counter[str]:
    return Counter(token.casefold() for token in TOKEN_RE.findall(text))


def page_shell(
    page: dict[str, object],
    pages: list[dict[str, object]],
    modules: list[dict[str, object]],
    headings: list[dict[str, object]],
    context: dict[str, object],
    article: str,
    index: int,
) -> str:
    destination = OUTPUT / str(page["path"])
    css_href = rel_url(destination, OUTPUT / "styles.css")
    js_href = rel_url(destination, OUTPUT / "app.js")
    index_href = rel_url(destination, OUTPUT / "search-index.json")
    site_root = rel_url(destination, OUTPUT)
    if not site_root.endswith("/"):
        site_root += "/"
    original_href = rel_url(destination, Path(str(page["source"])))
    current_href = destination.name
    sidebars = []
    for module in modules:
        links = []
        for entry in module["pages"]:
            target = OUTPUT / str(entry["path"])
            href = rel_url(destination, target)
            current = " aria-current=\"page\"" if entry["path"] == page["path"] else ""
            links.append(
                f'<li><a href="{html.escape(href, quote=True)}"{current}>'
                f'{html.escape(str(entry["title"]))}</a></li>'
            )
        sidebars.append(
            f'<details class="sidebar-module" data-module="{html.escape(str(module["dir"]), quote=True)}" open>'
            f'<summary>{html.escape(str(module["name"]))}</summary>'
            f'<ul>{"".join(links)}</ul></details>'
        )
    outline = "".join(
        f'<li class="outline-level-{heading["level"]}"><a href="#{html.escape(str(heading["id"]), quote=True)}">'
        f'{html.escape(str(heading["text"]))}</a></li>'
        for heading in headings
    )
    previous = pages[index - 1] if index > 0 else None
    following = pages[index + 1] if index + 1 < len(pages) else None
    previous_link = ""
    next_link = ""
    if previous:
        href = rel_url(destination, OUTPUT / str(previous["path"]))
        previous_link = f'<a class="pager-previous" href="{html.escape(href, quote=True)}"><span>Previous</span><strong>{html.escape(str(previous["title"]))}</strong></a>'
    if following:
        href = rel_url(destination, OUTPUT / str(following["path"]))
        next_link = f'<a class="pager-next" href="{html.escape(href, quote=True)}"><span>Next</span><strong>{html.escape(str(following["title"]))}</strong></a>'
    title = html.escape(str(page["title"]))
    module = html.escape(str(page["module"]))
    return f"""<!doctype html>
<html lang="en" data-site-root="{html.escape(site_root, quote=True)}" data-search-index="{html.escape(index_href, quote=True)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>{title} — StudioTips</title>
<script>(function(){{try{{var t=localStorage.getItem('studiotips-theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}}catch(_e){{}}}})();</script>
<link rel="stylesheet" href="{html.escape(css_href, quote=True)}">
<script src="{html.escape(js_href, quote=True)}" defer></script>
</head>
<body>
<a class="skip-link" href="#main-content">Skip to content</a>
<header class="site-header">
  <button class="mobile-menu-button" type="button" aria-controls="site-sidebar" aria-expanded="false">Menu</button>
  <a class="brand" href="{html.escape(rel_url(destination, OUTPUT / '0_table_of_contents.html'), quote=True)}">StudioTips</a>
  <form class="search-form" role="search">
    <svg class="search-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.8"></circle><path d="m16 16 5 5"></path></svg>
    <input id="site-search" type="search" autocomplete="off" placeholder="Search documentation" aria-label="Search documentation">
    <kbd class="search-shortcut">Ctrl K / Cmd K</kbd>
  </form>
  <button class="theme-toggle" type="button" aria-label="Toggle light and dark mode" title="Toggle light and dark mode">
    <svg class="theme-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"></circle><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"></path></svg>
    <span>Theme</span>
  </button>
</header>
<div class="search-results" id="search-results" role="listbox" aria-label="Search results" hidden></div>
<div class="mobile-scrim" data-close-menu hidden></div>
<div class="site-layout">
  <aside class="site-sidebar" id="site-sidebar" aria-label="Documentation navigation">
    <nav><a class="home-link" href="{html.escape(rel_url(destination, OUTPUT / '0_table_of_contents.html'), quote=True)}">Table of Contents</a>{"".join(sidebars)}</nav>
  </aside>
  <main class="main-content" id="main-content">
    <nav class="breadcrumbs" aria-label="Breadcrumb"><a href="{html.escape(rel_url(destination, OUTPUT / '0_table_of_contents.html'), quote=True)}">Home</a><span aria-hidden="true">/</span><span>{module}</span><span aria-hidden="true">/</span><span aria-current="page">{title}</span></nav>
    <p class="original-link"><a href="{html.escape(original_href, quote=True)}" target="_blank" rel="noopener noreferrer">View original HTML</a></p>
    <article class="doc-content">{article}</article>
    <nav class="page-pager" aria-label="Page navigation">{previous_link}{next_link}</nav>
    <footer class="site-footer">StudioTips documentation</footer>
  </main>
  <aside class="page-outline" aria-label="On this page">
    <h2 id="page-outline-heading">On this page</h2><nav><ul>{outline}</ul></nav>
  </aside>
</div>
</body>
</html>
"""


def modules_from_pages(pages: list[dict[str, object]]) -> list[dict[str, object]]:
    modules_by_dir: dict[str, dict[str, object]] = {}
    for page in pages:
        module_dir = str(page["module_dir"])
        if not module_dir:
            continue
        modules_by_dir.setdefault(
            module_dir,
            {"name": page["module"], "dir": module_dir, "pages": []},
        )["pages"].append(page)
    return sorted(
        modules_by_dir.values(),
        key=lambda item: (number_prefix(str(item["dir"])), str(item["name"]).casefold()),
    )


def build_search_index(pages: list[dict[str, object]]) -> dict[str, object]:
    modules = []
    for module in modules_from_pages(pages):
        modules.append(
            {
                "name": module["name"],
                "path": module["dir"],
                "pages": [
                    {
                        "path": page["path"],
                        "title": page["title"],
                    }
                    for page in module["pages"]
                ],
            }
        )
    return {
        "project": "StudioTips",
        "modules": modules,
        "pages": [
            {
                "path": page["path"],
                "module": page["module"],
                "title": page["title"],
                "headings": page["headings"],
                "text": page["body_text"],
            }
            for page in pages
        ],
    }


def verify_page_content(page: dict[str, object], markup: str) -> list[str]:
    expected = token_counts(str(page["body_text"]))
    actual = token_counts(page_text_from_html(markup))
    missing = []
    for token, count in expected.items():
        if actual[token] < count:
            missing.append(f"{token} (expected {count}, found {actual[token]})")
    return missing


def load_old_manifest() -> set[str]:
    try:
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        return set(data.get("generated_pages", []))
    except (OSError, ValueError, TypeError):
        return set()


def main() -> int:
    sources = source_files()
    if not sources:
        raise RuntimeError(f"No source HTML files found under {ROOT}")
    pages = collect_pages(sources)
    alias_map, source_map = build_link_map(pages)
    modules = modules_from_pages(pages)
    context: dict[str, object] = {
        "pages": pages,
        "alias_map": alias_map,
        "source_map": source_map,
        "destination": None,
        "image_count": 0,
        "image_errors": [],
        "decorative_icons": 0,
        "unresolved_links": [],
        "dead_downloads": [],
    }
    duplicate_ids: list[dict[str, str]] = []
    content_errors = []
    generated_pages = []
    report_pages = []

    OUTPUT.mkdir(parents=True, exist_ok=True)
    old_generated = load_old_manifest()
    current_sources = {str(page["path"]) for page in pages}
    for stale in old_generated - current_sources:
        stale_path = (OUTPUT / stale).resolve()
        if stale_path.is_relative_to(OUTPUT.resolve()) and stale_path.is_file():
            stale_path.unlink()

    for index, page in enumerate(pages):
        destination = OUTPUT / str(page["path"])
        destination.parent.mkdir(parents=True, exist_ok=True)
        context["destination"] = destination
        headings = prepare_headings(page["body"], duplicate_ids)
        page["headings"] = headings
        context["heading_ids"] = {
            node.attrs["id"]
            for node in walk(page["body"])
            if node.tag in {"h2", "h3", "h4", "h5", "h6"} and node.attrs.get("id")
        }
        article = render_children(page["body"], page, context)
        markup = page_shell(page, pages, modules, headings, context, article, index)
        missing = verify_page_content(page, markup)
        if missing:
            content_errors.append({"source": page["path"], "missing_tokens": missing})
        destination.write_text(markup, encoding="utf-8", newline="\n")
        generated_pages.append(str(page["path"]))
        report_pages.append(
            {
                "source": page["path"],
                "title": page["title"],
                "module": page["module"],
                "headings": len(headings),
                "images": len(find_image_nodes(page["body"])),
            }
        )

    search_index = build_search_index(pages)
    (OUTPUT / "search-index.json").write_text(
        json.dumps(search_index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    redirect_target = "0_table_of_contents.html" if "0_table_of_contents.html" in current_sources else generated_pages[0]
    (OUTPUT / "index.html").write_text(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f'<meta http-equiv="refresh" content="0; url={html.escape(redirect_target, quote=True)}">'
        f'<title>StudioTips</title></head><body><a href="{html.escape(redirect_target, quote=True)}">Open documentation</a></body></html>\n',
        encoding="utf-8",
        newline="\n",
    )

    broken = list(context["image_errors"])
    unresolved = list(dict.fromkeys(
        (item["source"], item["href"]) for item in context["unresolved_links"]
    ))
    report = {
        "source_page_count": len(sources),
        "converted_page_count": len(generated_pages),
        "modules": [{"name": module["name"], "page_count": len(module["pages"])} for module in modules],
        "preserved_content_images": context["image_count"],
        "decorative_callout_icons_converted": context["decorative_icons"],
        "image_errors": broken,
        "unresolved_internal_links": [
            {"source": source, "href": href} for source, href in unresolved
        ],
        "dead_download_links_removed": context["dead_downloads"],
        "duplicate_anchor_ids": duplicate_ids,
        "content_verification_errors": content_errors,
        "pages": report_pages,
    }
    (OUTPUT / "build-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    MANIFEST_PATH.write_text(
        json.dumps({"generated_pages": generated_pages}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    image_errors = len(broken)
    print(f"HTML de origem: {len(sources)}")
    print(f"Páginas convertidas: {len(generated_pages)}")
    print(f"Módulos: {len(modules)}")
    print(f"Imagens de conteúdo preservadas: {context['image_count']}")
    print(f"Ícones de callout convertidos: {context['decorative_icons']}")
    print(f"Imagens com dados inválidos: {image_errors}")
    print(f"Links internos não mapeados: {len(unresolved)}")
    print(f"Erros de preservação de conteúdo: {len(content_errors)}")
    print(f"Relatório: {OUTPUT / 'build-report.json'}")
    return 1 if content_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
