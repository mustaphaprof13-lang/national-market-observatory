#!/usr/bin/env python3
from __future__ import annotations
import argparse, stat, unicodedata
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

MAX_ENTRIES=10_000
MAX_TOTAL_SIZE=500*1024*1024
MAX_FILE_SIZE=100*1024*1024
MAX_RATIO=200
CHUNK=1024*1024

def _validated_entries(bundle):
    infos=bundle.infolist()
    if len(infos)>MAX_ENTRIES: raise ValueError("Archive contains too many entries")
    kinds={}
    explicit=set()
    validated=[]
    declared_total=0
    for info in infos:
        name=info.filename
        if not name or "\\" in name or "\x00" in name or name.startswith("/"):
            raise ValueError(f"Unsafe archive path: {name!r}")
        raw=name[:-1] if name.endswith("/") else name
        raw_parts=raw.split("/")
        if not raw_parts or any(p in ("",".","..") for p in raw_parts):
            raise ValueError(f"Unsafe archive path: {name!r}")
        path=PurePosixPath(raw)
        if path.is_absolute() or len(path.parts)!=len(raw_parts):
            raise ValueError(f"Ambiguous archive path: {name!r}")
        if any(p.lower()==".git" for p in path.parts):
            raise ValueError("Archive must not contain Git metadata (.git)")
        if any(":" in p for p in path.parts):
            raise ValueError(f"Drive-qualified or alternate-stream path: {name!r}")
        mode=(info.external_attr>>16)&0xFFFF
        kind=stat.S_IFMT(mode)
        if kind not in (0,stat.S_IFREG,stat.S_IFDIR):
            raise ValueError(f"Special files and symlinks are not allowed: {name!r}")
        by_name=info.is_dir()
        by_mode=kind==stat.S_IFDIR
        if by_name and kind==stat.S_IFREG:
            raise ValueError(f"Conflicting directory metadata: {name!r}")
        is_dir=by_name or by_mode
        normalized="/".join(path.parts)
        exact_parts=[]; folded_parts=[]
        for i,part in enumerate(path.parts):
            exact_parts.append(part)
            folded_parts.append(unicodedata.normalize("NFC",part).casefold())
            key="/".join(folded_parts); exact="/".join(exact_parts)
            final=i==len(path.parts)-1
            expected_dir=(not final) or is_dir
            previous=kinds.get(key)
            if previous:
                old_exact,old_dir,old_explicit=previous
                if old_exact!=exact:
                    raise ValueError(f"Case/Unicode-colliding path: {name!r}")
                if final and old_explicit:
                    raise ValueError(f"Duplicate archive path: {name!r}")
                if old_dir!=expected_dir and not (final and old_dir and is_dir):
                    raise ValueError(f"File/directory path conflict: {name!r}")
            else:
                kinds[key]=(exact,expected_dir,False)
            if final:
                kinds[key]=(exact,is_dir,True); explicit.add(key)
        if is_dir:
            if info.file_size: raise ValueError(f"Directory entry has nonzero size: {name!r}")
        else:
            if info.file_size>MAX_FILE_SIZE: raise ValueError(f"Entry too large: {name!r}")
            declared_total+=info.file_size
            if declared_total>MAX_TOTAL_SIZE: raise ValueError("Archive total size limit exceeded")
            if info.file_size and info.file_size/max(info.compress_size,1)>MAX_RATIO:
                raise ValueError(f"Suspicious compression ratio: {name!r}")
        validated.append((info,path,is_dir))
    return validated

def safe_extract(archive_path:Path,destination:Path):
    archive_path=archive_path.resolve()
    destination.mkdir(parents=True,exist_ok=True)
    if any(destination.iterdir()): raise ValueError("Extraction destination must be empty")
    with ZipFile(archive_path) as bundle:
        entries=_validated_entries(bundle)
        total=0
        for info,relative,is_dir in entries:
            target=destination.joinpath(*relative.parts)
            root=destination.resolve(); resolved=target.resolve()
            if root not in resolved.parents and resolved!=root:
                raise ValueError(f"Path escapes extraction directory: {info.filename!r}")
            if is_dir:
                target.mkdir(parents=True,exist_ok=True); continue
            target.parent.mkdir(parents=True,exist_ok=True)
            written=0
            with bundle.open(info) as source,target.open("xb") as output:
                while True:
                    chunk=source.read(CHUNK)
                    if not chunk: break
                    written+=len(chunk); total+=len(chunk)
                    if written>MAX_FILE_SIZE or total>MAX_TOTAL_SIZE:
                        raise ValueError("Actual extracted data exceeds configured limits")
                    output.write(chunk)
            if written!=info.file_size: raise ValueError(f"ZIP size mismatch: {info.filename!r}")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("archive",type=Path); parser.add_argument("destination",type=Path)
    args=parser.parse_args(); safe_extract(args.archive,args.destination)
if __name__=="__main__": main()
