#!/usr/bin/env python3
"""Public-only v1.1 acceptance checks. Uses the already-published EPUB, not private inputs."""
import argparse
import datetime
import hashlib
import json
import posixpath
import re
import struct
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

HASH = "02e3713f4cd1658afcddb2092b8367981eed3b576b4c9ba10dc6a5ee656ea8e7"
SIZE = 5000068
EPUB = "assets/thirty-two-classic-bedtime-stories.epub"
X = "{http://www.w3.org/1999/xhtml}"
BOOK = "Thirty-Two Classic Bedtime Stories"
LICENCE = "https://creativecommons.org/licenses/by-nc/4.0/"
N = 32
PAGES = {"index.html", "sources.html", *(f"stories/{n:02d}.html" for n in range(1, N+1))}
IMAGES = {"assets/cover.jpg", *(f"assets/stories/tale-{n:02d}.png" for n in range(1, N+1))}
FILES = {*PAGES, *IMAGES, EPUB, "styles.css", "manifest.json", ".nojekyll", "CONTENT-LICENSE.md"}
ROOT_FILES = {"LICENSE", "CONTENT-LICENSE.md", ".github/workflows/validate.yml", "tools/validate_site.py"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def text(e):
    return "".join(e.itertext())


def classes(root, name):
    return [e for e in root.iter() if name in e.get("class","").split()]


def parse_html(path):
    raw = path.read_text(encoding="utf-8")
    xml = re.sub(r"<(meta|link|img)([^>]*?)(?<!/)>", r"<\1\2 />", raw)
    return ET.fromstring(xml)


def xml(book, path):
    return ET.fromstring(book.read(path))


def external_links(root):
    return [(text(e), e.get("href")) for e in root.iter() if e.tag in {"a",X+"a"} and urlsplit(e.get("href","")).scheme]


def check_links(trees, folder):
    allowed = {"html","head","meta","title","link","body","header","nav","main","section","article","figure","div","h1","h2","h3","p","ol","ul","li","a","span","img","em","strong","footer"}
    for path, root in trees.items():
        require(root.get("lang")=="en-GB", f"Language: {path}")
        ids=[e.get("id") for e in root.iter() if e.get("id")]
        require(len(ids)==len(set(ids)), f"Duplicate IDs: {path}")
        require(len(root.findall(".//h1"))==1 and len(root.findall(".//main"))==1, f"Heading/landmark: {path}")
        for e in root.iter():
            require(e.tag in allowed, f"Forbidden HTML element {e.tag}: {path}")
            require(not any(a.startswith("on") or a in {"style","srcset","action","ping"} for a in e.attrib), f"Unexpected executable/tracking attribute: {path}")
            if e.tag=="img":
                require(bool(e.get("alt")), f"Missing image alt: {path}")
            if e.tag=="link":
                require(e.get("rel")=="stylesheet", f"Unexpected resource: {path}")
            for attr in ("src","href"):
                value=e.get(attr)
                if not value:
                    continue
                u=urlsplit(value)
                if u.scheme or u.netloc:
                    require(e.tag=="a" and attr=="href" and u.scheme=="https" and bool(u.netloc), f"External resource or unsafe URL: {path}: {value}")
                    continue
                require(not u.path.startswith("/") and not u.query and "\\" not in value, f"Non-relative URL: {path}: {value}")
                target=posixpath.normpath(posixpath.join(posixpath.dirname(path),unquote(u.path))) if u.path else path
                require(target in FILES and (folder/target).is_file(), f"Broken local path: {path}: {value}")
                if u.fragment:
                    require(target in trees and any(el.get("id")==unquote(u.fragment) for el in trees[target].iter()), f"Broken fragment: {path}: {value}")


def validate(folder, release=False, repo=False):
    require(folder.is_dir() and not folder.is_symlink(), "Website folder missing or symlink")
    paths=list(folder.rglob("*"))
    require(not any(p.is_symlink() for p in paths), "Symlink in site")
    require({p.relative_to(folder).as_posix() for p in paths if p.is_file()}==FILES, "Unexpected/missing public files")
    if repo:
        root=folder.parent
        tracked={p.decode() for p in subprocess.check_output(["git","ls-files","-z"],cwd=root).split(b"\0") if p}
        require(tracked == ROOT_FILES|{f"docs/{p}" for p in FILES}, "Repository tracked-file allowlist mismatch")
        require((root/"CONTENT-LICENSE.md").read_bytes()==(folder/"CONTENT-LICENSE.md").read_bytes(), "Repository content licence differs")
    data=(folder/EPUB).read_bytes()
    require(len(data)==SIZE and sha(data)==HASH,"EPUB is not the published edition")
    manifest=json.loads((folder/"manifest.json").read_text())
    require(manifest["version"]=="1.1" and manifest["story_count"]==N and manifest["title"]==BOOK,"Manifest mismatch")
    require(manifest["download"]=={"path":EPUB,"bytes":SIZE,"sha256":HASH}, "Download manifest mismatch")
    require(manifest["reader"]=={"story_count":N,"entry":"stories/01.html"},"Reader manifest mismatch")
    require(manifest["release_status"] in ({"approved_for_publication"} if release else {"preview_pending_owner_approval","approved_for_publication"}),"Release approval missing or invalid")
    if manifest["release_status"]=="approved_for_publication":
        approval=manifest.get("approval_date", "")
        require(isinstance(approval,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", approval),"Release approval date missing or invalid")
        require(datetime.date.fromisoformat(approval).isoformat()==approval,"Release approval date invalid")
    require(not re.search(r"@import|url\s*\(", (folder/"styles.css").read_text(),re.I),"CSS external resource/import")
    trees={name:parse_html(folder/name) for name in sorted(PAGES)}
    check_links(trees,folder)
    index=trees["index.html"]; sources=trees["sources.html"]
    require(text(index.find(".//h1"))==BOOK,"Homepage title mismatch")
    require(any(e.get("download")==Path(EPUB).name and e.get("href")==EPUB for e in index.iter("a")),"Missing original download")
    require(len(classes(index,"story-group"))>0,"Missing groups")
    rows=classes(index,"story-row")
    require(len(rows)==N,"Contents count mismatch")
    note_sections=classes(sources,"source-note")
    require(len(note_sections)==N,"Source note count mismatch")
    with zipfile.ZipFile(folder/EPUB) as book:
        require(book.testzip() is None,"Bad EPUB ZIP")
        require((folder/"assets/cover.jpg").read_bytes()==book.read("OEBPS/images/cover.jpg"),"Cover differs")
        nav=xml(book,"OEBPS/nav.xhtml").find(f".//{X}nav[@id='toc']/{X}ol")
        epub_groups=[li for li in nav if li.find(X+"span") is not None]
        require([(g.findtext(X+"span"),len(g.findall(f"{X}ol/{X}li"))) for g in epub_groups]==[(text(g.find("h3")),len(classes(g,"story-row"))) for g in classes(index,"story-group")],"Contents grouping differs")
        publication=xml(book,"OEBPS/publication.xhtml").find(f"{X}body/{X}section")
        expected=[text(p) for p in publication.findall(X+"p") if not p.get("class") and not text(p).startswith("See ")]
        displayed=index.find(".//section[@id='publication']")
        require([text(p) for p in displayed.findall("p")][:len(expected)]==expected,"Publication wording differs")
        original_notes=xml(book,"OEBPS/sources.xhtml").find(f"{X}body/{X}section")
        require([text(p) for p in sources.findall("body/main/p")]==[text(p) for p in original_notes.findall(X+"p")],"Source introduction differs")
        expected_notes=original_notes.findall(X+"section")
        require(len(expected_notes)==N,"EPUB source count mismatch")
        for n,(row,note,orig_note) in enumerate(zip(rows,note_sections,expected_notes),1):
            page=trees[f"stories/{n:02d}.html"]
            chapter=xml(book,f"OEBPS/tale-{n:02d}.xhtml").find(f"{X}body/{X}section")
            title=chapter.findtext(X+"h1"); timing=chapter.find(f"{X}p[@class='time']").text
            link=row.find("a")
            require(row.get("id")==f"story-{n}" and text(link)==title and link.get("href")==f"stories/{n:02d}.html", f"Contents row {n} differs")
            require(text(row.find("span"))==timing.removeprefix("About ").removesuffix(" minutes")+" min",f"Contents time {n} differs")
            require(text(page.find(".//h1"))==title and text(classes(page,"story-reading-time")[0])==timing,f"Story {n} heading/time differs")
            original=[text(p) for p in chapter.findall(X+"p") if not p.get("class")]
            prose=classes(page,"story-text")[0]
            require(all(p.tag=="p" and not p.attrib and not len(p) for p in prose),f"Story {n} unexpected prose markup")
            rendered=[text(p) for p in prose]
            require(original==rendered, f"Story {n} paragraphs differ")
            require(external_links(page)==[("CC BY-NC 4.0",LICENCE)],f"Story {n} unexpected external links")
            original_img=chapter.find(f"{X}div/{X}img")
            img=classes(page,"story-illustration")[0].find("img")
            image_path=f"assets/stories/tale-{n:02d}.png"
            image_bytes=(folder/image_path).read_bytes()
            require(image_bytes==book.read("OEBPS/"+original_img.get("src")),f"Story {n} illustration bytes differ")
            w,h=struct.unpack(">II",image_bytes[16:24])
            require(img.get("src")=="../"+image_path and img.get("alt")==original_img.get("alt") and (int(img.get("width")),int(img.get("height")))==(w,h),f"Story {n} illustration markup differs")
            links=[a.get("href") for a in page.iter("a")]
            require(f"../sources.html#note-{n}" in links and f"../index.html#story-{n}" in links and LICENCE in links,f"Story {n} missing navigation/licence")
            require([a.get("href") for a in page.iter("a") if a.get("rel")=="prev"]==([f"{n-1:02d}.html"] if n>1 else []),f"Previous story {n} differs")
            require([a.get("href") for a in page.iter("a") if a.get("rel")=="next"]==([f"{n+1:02d}.html"] if n<N else []),f"Next story {n} differs")
            require(note.get("id")==orig_note.get("id")==f"note-{n}" and text(note.find("h2"))==text(orig_note.find(X+"h2")),f"Source title {n} differs")
            require([text(p) for p in note.findall("p")]==[text(p) for p in orig_note.findall(X+"p")] and external_links(note)==external_links(orig_note),f"Source note {n} differs")
        require(external_links(sources)==external_links(original_notes)+[("CC BY-NC 4.0",LICENCE)],"Source external links differ")
    print(f"Static site validation passed: {N} original stories and illustrations, {len(PAGES)} pages, internal links, source notes, licence, and unchanged EPUB SHA-256 {HASH}.")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--release",action="store_true",help="Require approved release metadata")
    parser.add_argument("--repo",action="store_true",help="Check exact git-tracked repository allowlist")
    args=parser.parse_args()
    validate(args.folder.absolute(),args.release,args.repo)


if __name__=="__main__":
    main()
