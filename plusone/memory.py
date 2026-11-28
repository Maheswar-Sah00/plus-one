"""The owner's notes about people: one Markdown file per person in Box, searched with Pinecone.

Box holds memory the owner can read and edit ("Plus One/people/dana@example.com.md").
A note can carry simple lines the code reads (no model):

    prefer: morning
    duration: 45
    tz: Europe/Berlin
    name: Dana Weber

Pinecone indexes the notes so a voice request like "find 30 min with Dana" resolves to
an email address. Both are reached only through Fly connectors.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from .gateway import Gateway

PEOPLE_FOLDER = os.environ.get("PLUSONE_BOX_FOLDER_ID", "")   # Box folder id of Plus One/people
INDEX = os.environ.get("PLUSONE_PINECONE_INDEX", "plusone-people")
NAMESPACE = "people"


@dataclass
class Prefs:
    prefer: str | None = None
    duration: int | None = None
    tz: str | None = None
    name: str | None = None


def parse_prefs(text: str) -> Prefs:
    p = Prefs()
    for line in text.splitlines():
        m = re.match(r"^\s*(prefer|duration|tz|name)\s*:\s*(.+?)\s*$", line, re.I)
        if not m:
            continue
        k, v = m.group(1).lower(), m.group(2)
        if k == "prefer" and v.lower() in ("morning", "afternoon", "evening"):
            p.prefer = v.lower()
        elif k == "duration" and re.fullmatch(r"[0-9]{1,3}", v) and 10 <= int(v) <= 180:
            p.duration = int(v)
        elif k == "tz":
            p.tz = v
        elif k == "name":
            p.name = v[:80]
    return p


class Box:
    def __init__(self, gw: Gateway, base: str, folder_id: str = PEOPLE_FOLDER):
        self.gw, self.base, self.folder = gw, base, folder_id

    def _find(self, filename: str) -> str | None:
        r = self.gw.call(self.base, "GET", f"/2.0/folders/{self.folder}/items",
                         params={"limit": 1000, "fields": "id,name,type"}, note="box list")
        r.raise_for_status()
        for e in r.json().get("entries", []):
            if e.get("type") == "file" and e.get("name", "").lower() == filename.lower():
                return e["id"]
        return None

    def read_note(self, email: str) -> str:
        if not (self.base and self.folder):
            return ""
        fid = self._find(f"{email}.md")
        if not fid:
            return ""
        r = self.gw.call(self.base, "GET", f"/2.0/files/{fid}/content", note="box read", follow_redirects=True)
        return r.text if r.status_code == 200 else ""

    def write_note(self, email: str, text: str) -> None:
        if not (self.base and self.folder):
            return
        fid = self._find(f"{email}.md")
        files = {"file": (f"{email}.md", text.encode(), "text/markdown")}
        if fid:  # upload a new version
            path = f"/upload/2.0/files/{fid}/content"
            data = {}
        else:
            path = "/upload/2.0/files/content"
            data = {"attributes": f'{{"name":"{email}.md","parent":{{"id":"{self.folder}"}}}}'}
        self.gw.call(self.base, "POST", path, files=files, data=data, note="box write")


class People:
    """Pinecone index with integrated embeddings: upsert text, search by text."""

    def __init__(self, gw: Gateway, base: str, index: str = INDEX):
        self.gw, self.base, self.index = gw, base, index

    def upsert(self, email: str, note: str, name: str | None) -> None:
        if not self.base:
            return
        rec = {"_id": email, "text": f"{name or ''} {email}\n{note}"[:4000], "email": email}
        self.gw.call(self.base, "POST", f"/indexes/{self.index}/records/namespaces/{NAMESPACE}/upsert",
                     content=(__import__("json").dumps(rec) + "\n").encode(),
                     headers={"Content-Type": "application/x-ndjson"},
                     note="pinecone upsert")

    def find(self, query: str, k: int = 3) -> list[dict]:
        if not self.base:
            return []
        r = self.gw.call(self.base, "POST", f"/indexes/{self.index}/records/namespaces/{NAMESPACE}/search",
                         json={"query": {"inputs": {"text": query}, "top_k": k},
                               "fields": ["email"]},
                         note="pinecone search")
        if r.status_code != 200:
            return []
        hits = r.json().get("result", {}).get("hits", [])
        return [{"email": h.get("fields", {}).get("email", h.get("_id")), "score": h.get("_score", 0)} for h in hits]
