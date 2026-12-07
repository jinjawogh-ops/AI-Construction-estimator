"""Back up local estimate data into a new folder, or restore it to a different new folder."""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile

from db_engine import PDF_HASH

DB = 'estimate.sqlite'
INDEX = 'estimate_search.sqlite'
ORIGINAL = 'registered-standard.pdf'
MANIFEST = 'manifest.json'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)


def confined_file(folder, name):
    """Accept only ordinary files inside the selected root, including on Windows."""
    parts=Path(name).parts
    path=folder
    for i,part in enumerate(('', *parts)):
        path=path / part
        info=path.lstat()
        expected=stat.S_ISREG if i==len(parts) else stat.S_ISDIR
        if not expected(info.st_mode) or getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('백업 자료 경로에 연결 또는 일반 파일이 아닌 항목이 있습니다.')
    return path


def database_file(folder, name, live=False):
    path=confined_file(folder,name)
    for suffix in ('-wal','-shm','-journal'):
        try:confined_file(folder,name+suffix)
        except FileNotFoundError:continue
        if not live:raise ValueError('백업 사본에는 SQLite 보조 파일을 둘 수 없습니다.')
    return path


def validation(folder):
    with closing(readonly(database_file(folder,DB))) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('데이터베이스 무결성 또는 참조 오류가 있습니다.')
        rows = (db.execute('SELECT sha256,stored_name FROM source_documents').fetchall()
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_documents'").fetchone() else [])
        if not db.execute('SELECT 1 FROM documents WHERE sha256=?', (PDF_HASH,)).fetchone():
            raise ValueError('DB에 기본 원문이 등록되지 않았습니다.')
    with closing(readonly(database_file(folder,INDEX))) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or not db.execute('SELECT 1 FROM metadata WHERE hash=?', (PDF_HASH,)).fetchone():
            raise ValueError('검색 색인이 손상됐거나 기본 원문 해시와 다릅니다.')
    if any(name != sha+'.pdf' or len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha) for sha,name in rows):
        raise ValueError('등록 원문의 파일명이 올바르지 않습니다.')
    return {f'sources/{name}':sha for sha,name in rows}


def payload_hashes(folder):
    sources=validation(folder)
    hashes = {DB:digest(confined_file(folder,DB)), INDEX:digest(confined_file(folder,INDEX)), ORIGINAL:PDF_HASH, **sources}
    for name, checksum in hashes.items():
        if digest(confined_file(folder,name)) != checksum:
            raise ValueError(f'원문 또는 자료의 SHA-256 불일치: {name}')
    return hashes


def backup(data, pdf, destination):
    def build(stage):
        with closing(readonly(database_file(data,DB,live=True))) as src, closing(sqlite3.connect(stage / DB)) as dst:
            src.backup(dst)
            dst.execute('PRAGMA journal_mode=DELETE')
        with closing(readonly(database_file(data,INDEX,live=True))) as src, closing(sqlite3.connect(stage / INDEX)) as dst:
            src.backup(dst)
            dst.execute('PRAGMA journal_mode=DELETE')
        shutil.copyfile(pdf, stage / ORIGINAL)
        files=validation(stage)
        if files:
            (stage / 'sources').mkdir()
            for name in files:
                shutil.copyfile(confined_file(data,name), stage / name)
        (stage / MANIFEST).write_text(json.dumps({'format':1,'files':payload_hashes(stage)},indent=2),encoding='utf-8')
    publish_new(destination,build)


def restore(archive, destination):
    def build(stage):
        manifest=json.loads(confined_file(archive,MANIFEST).read_text(encoding='utf-8'))
        expected=payload_hashes(archive)
        if not isinstance(manifest,dict) or manifest.get('format')!=1 or manifest.get('files')!=expected:
            raise ValueError('백업 파일 목록 또는 SHA-256이 다릅니다.')
        # Copy only the files derived from SQLite and the fixed baseline, never paths from the manifest.
        for name in expected:
            target=stage / name
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(confined_file(archive,name),target)
        if payload_hashes(stage)!=manifest['files']:
            raise ValueError('복구 사본을 확인할 수 없습니다.')
    publish_new(destination,build)


def publish_new(destination, build):
    if destination.exists():
        raise ValueError('저장 대상 폴더가 이미 있습니다. 새 경로를 지정하세요.')
    with tempfile.TemporaryDirectory(prefix='.estimate-copy-',dir=destination.parent) as tmp:
        stage=Path(tmp) / 'staged'
        stage.mkdir()
        build(stage)
        if destination.exists():
            raise ValueError('저장 대상 폴더가 이미 있습니다.')
        stage.rename(destination)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='command',required=True)
    b=subs.add_parser('backup')
    b.add_argument('--data-dir',type=Path,required=True)
    b.add_argument('--pdf',type=Path,required=True)
    b.add_argument('--destination',type=Path,required=True)
    r=subs.add_parser('restore')
    r.add_argument('--archive',type=Path,required=True)
    r.add_argument('--destination',type=Path,required=True)
    a=parser.parse_args()
    try:
        if a.command=='backup':backup(a.data_dir,a.pdf,a.destination)
        else:restore(a.archive,a.destination)
    except (OSError,sqlite3.Error,ValueError) as ex:
        parser.exit(1,f'백업/복구 실패: {ex}\n')
    print(a.destination.resolve())


if __name__=='__main__':
    main()
