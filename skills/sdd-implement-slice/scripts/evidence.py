#!/usr/bin/env python3
"""Record checks, verify local evidence references, or publish report facts."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from queue import Queue, Empty
import re
import signal
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4


PREFIX = 'sdd-check-'
IDENTIFIER = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
QUOTE = re.compile(r'^ {0,3}> ?')
LIST_ITEM = re.compile(r'^ {0,3}(?:[-+*]|[0-9]{1,9}[.)])(?:( +)|$)')
THEMATIC = re.compile(r'^ {0,3}(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$')
DESTINATION = r'(?:<([^>\n]+)>|((?:[^\s()]|\([^\s()]*\))+))'
TITLE = r'(?:"[^"\n]*"|\x27[^\x27\n]*\x27|\([^()\n]*\))'
LINK = re.compile(r'(?<![!\\])\[([^\]\n]*)\](?:\(' + DESTINATION +
                  r'(?:[ \t]+' + TITLE + r')?[ \t]*\)|\[([^\]\n]*)\])?')
LINK_START = re.compile(r'(?<![!\\])\[[^\]\n]*\]\(')
DEFINITION = re.compile(r'^ {0,3}\[([^\]\n]+)\]:[ \t]*' + DESTINATION +
                        r'(?:[ \t]+(?:"[^"]*"|\x27[^\x27]*\x27|\([^)]*\)))?[ \t]*$')
SHA = re.compile(r'[a-f0-9]{64}\Z')
REVIEW_TABLE_HEADER = ('| Check | Exact command or source | Result | Currency / limitation |',
                       '|---|---|---|---|')
FACTS_START = '<!-- sdd-evidence-facts:start -->'
FACTS_END = '<!-- sdd-evidence-facts:end -->'
FACTS_MARKER = re.compile(r'(?:<!--[ \t]*|^[ \t]*<![- \t]*)sdd-evidence-facts\b', re.IGNORECASE)
HTML_RAW_TEXT = {'script', 'style', 'textarea'}
HTML_CODE = HTML_RAW_TEXT | {'pre', 'code'}
HTML_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
             'meta', 'param', 'source', 'track', 'wbr'}
HTML_NAME = re.compile(r'[a-z][a-z0-9-]*')
HTML_BLOCK = re.compile(rf'^ {{0,3}}</?{HTML_NAME.pattern}(?=[ \t/>]|$)', re.IGNORECASE)


def now():
    return datetime.now(timezone.utc).isoformat()


def json_line(value):
    return (json.dumps(value, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')


def safe_name(name):
    path = PurePosixPath(name)
    if (not name or not name.isprintable() or '\\' in name or ':' in name or PureWindowsPath(name).drive
            or path.is_absolute() or '..' in path.parts or not path.parts):
        raise ValueError(f'Expected a project-relative file: {name!r}')
    return path.as_posix()


def checked_stat(root, name, *, directory=False):
    path = root
    for part in PurePosixPath(safe_name(name)).parts:
        path = path / part
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f'Symlink or reparse point in {name!r}')
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError(f'Not a project directory: {name!r}')
    if not directory and not stat.S_ISREG(info.st_mode):
        raise ValueError(f'Not a regular project file: {name!r}')
    return info


def check_link_origin(root, origin):
    # Link origins may be planned documents. Existing ancestors must still be local.
    try:
        checked_stat(root, origin)
    except FileNotFoundError:
        pass


@contextmanager
def parent_handle(root, name):
    if os.open not in os.supports_dir_fd or not hasattr(os, 'O_NOFOLLOW'):
        yield None
        return
    parents = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, parents)
    try:
        for part in PurePosixPath(name).parts[:-1]:
            child = os.open(part, parents, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory
    finally:
        os.close(directory)


@contextmanager
def opened(root, name, *, append=False):
    expected = checked_stat(root, name)
    if append and expected.st_nlink != 1:
        raise ValueError('Refusing a multiply linked log')
    flags = (os.O_RDWR | os.O_APPEND if append else os.O_RDONLY)
    flags |= getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with parent_handle(root, name) as directory:
        # A raced directory replacement cannot redirect this open.
        path = root / name if directory is None else PurePosixPath(name).name
        fd = os.open(path, flags, dir_fd=directory)
    with os.fdopen(fd, 'r+b' if append else 'rb') as stream:
        if not os.path.samestat(expected, os.fstat(fd)) or not os.path.samestat(expected, checked_stat(root, name)):
            raise ValueError(f'File replaced while opening: {name!r}')
        yield stream


def fingerprint(root, name):
    with opened(root, name) as stream:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(65536), b''):
            h.update(block)
        return h.hexdigest()


def read_markdown(root, name):
    if PurePosixPath(name).suffix.lower() != '.md':
        raise ValueError('Expected a Markdown file')
    with opened(root, name) as stream:
        return stream.read().decode('utf-8')


@contextmanager
def locked(stream):
    stream.seek(0)
    if os.name == 'nt':
        import msvcrt
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise ValueError('Another recorder has locked this log') from e
    else:
        import fcntl
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise ValueError('Another recorder has locked this log') from e
    try:
        yield
    finally:
        if os.name == 'nt':
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def slug(title):
    return re.sub(r'\s', '-', re.sub(r'[^\w\s-]', '', re.sub(r'<[^>]*>', '', title.strip().lower())))


def continue_containers(line, containers):
    """Remove matching quote markers and list-item content indentation."""
    for depth, width in enumerate(containers):
        if width is None:
            quote = QUOTE.match(line)
            if not quote:
                return line, depth
            line = line[quote.end():]
        elif line.startswith(' ' * width) or not line.strip():
            line = line[width:]
        else:
            return line, depth
    return line, len(containers)


def inline_prose(line, hidden='[]'):
    """Mask punctuation in code spans while preserving source offsets."""
    parts, cursor = [], 0
    for opening in re.finditer(r'`+', line):
        start = opening.start()
        if start < cursor:
            continue
        prefix = line[:start]
        if (len(prefix) - len(prefix.rstrip('\\'))) % 2:
            continue
        closing = re.search(r'(?<!`)' + re.escape(opening[0]) + r'(?!`)', line[opening.end():])
        if closing:
            end = opening.end() + closing.end()
            span = line[start:end]
            for character in hidden:
                span = span.replace(character, '\x00')
            parts.extend((line[cursor:start], span))
            cursor = end
    parts.append(line[cursor:])
    return ''.join(parts)


class ReportHTML(HTMLParser):
    """Keep managed markers outside raw markup and open HTML elements."""

    def reset(self):
        super().reset()
        self.tags = []
        self.raw_block = False
        self.marker = False

    @property
    def owns_lines(self):
        return self.raw_block or bool(self.tags)

    def feed_line(self, line):
        self.marker = False
        self.raw_block = bool(line.strip()) and (self.raw_block or bool(HTML_BLOCK.match(line)))
        if not self.owns_lines:
            line = inline_prose(line, '<>')
            line = re.sub(r'(?<!\\)(?:\\\\)*\\<', lambda escaped: escaped[0][:-1] + '\x00', line)
        self.feed(line + '\n')

    def handle_starttag(self, tag, attrs):
        if self.tags and self.tags[-1] in HTML_RAW_TEXT:
            return
        if (self.owns_lines or tag in HTML_CODE) and HTML_NAME.fullmatch(tag) and tag not in HTML_VOID:
            self.tags.append(tag)

    def handle_startendtag(self, tag, attrs):
        # A slash does not close a normal HTML element. Ambiguous layouts fail closed.
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if self.tags and self.tags[-1] == tag:
            self.tags.pop()

    def handle_comment(self, data):
        self.marker = f'<!--{data}-->' in (FACTS_START, FACTS_END)


def markdown(text, *, fact_markers=None):
    """Visible ATX headings, inline links and fenced block bounds (zero-based lines)."""
    heads, references, blocks, definitions, unsupported = [], [], {}, {}, []
    opened_fence = None
    comment = False
    previous = None
    containers = []
    paragraph = False
    html = ReportHTML() if fact_markers is not None else None
    for i, raw in enumerate(text.split('\n')):
        raw = raw.rstrip('\r')
        expanded = raw.expandtabs(4)
        if html is not None and html.owns_lines:
            # Raw HTML owns the input through a blank line and through any
            # unclosed element. Markdown-looking containers or fences inside
            # it cannot reset its state or make a managed marker visible.
            html.feed_line(expanded)
            paragraph = False
            continue
        line, depth = continue_containers(expanded, containers)
        if depth < len(containers):
            # A fenced block in a list or quote ends when its container ends.
            del containers[depth:]
            opened_fence = None
        elif opened_fence:
            start, delimiter = opened_fence
            match = FENCE.match(line)
            if match and match[1][0] == delimiter[0] and len(match[1]) >= len(delimiter) and not match[2].strip():
                blocks[start] = i
                opened_fence = None
            continue
        while not comment:
            quote = QUOTE.match(line)
            item = LIST_ITEM.match(line)
            if quote:
                containers.append(None)
                line = line[quote.end():]
            elif item and not THEMATIC.fullmatch(line) and not (paragraph and line.strip() == '-'):
                padding = len(item[1] or '')
                width = item.end() - padding + (padding if 1 <= padding <= 4 else 1)
                containers.append(width)
                line = line[width:]
            else:
                break
            paragraph = False
        # Unlike ordinary paragraph continuations, indented code starts a
        # new block. Both its four columns and fences are container-relative.
        if line.startswith('    ') and not paragraph and not comment:
            continue
        if html is not None and not FENCE.match(line):
            html.feed_line(line)
            if html.owns_lines:
                paragraph = False
                continue
            if html.marker and not comment and not containers and raw in (FACTS_START, FACTS_END):
                fact_markers.add(i)
        if comment:
            if '-->' not in line:
                continue
            line = line.split('-->', 1)[1]
            comment = False
        line = re.sub(r'<!--.*?-->', '', line)
        if '<!--' in line:
            line = line.split('<!--', 1)[0]
            comment = True
        match = FENCE.match(line)
        if match and not (match[1][0] == '`' and '`' in match[2]):
            opened_fence = (i, match[1])
            paragraph = False
            continue
        heading = HEADING.match(line)
        paragraph = bool(line.strip()) and not heading and not THEMATIC.fullmatch(line)
        if heading:
            heads.append((i, slug(heading[1])))
        elif (previous and previous[0] == i - 1 and re.fullmatch(r' {0,3}(?:=+|-+)[ \t]*', line)):
            heads.append((previous[0], slug(previous[1])))
            paragraph = False
        previous = (i, line) if line.strip() and not heading and not line.lstrip().startswith(('#', '>', '-', '*')) else None
        definition = DEFINITION.fullmatch(line)
        if definition:
            paragraph = False
            label, angled, bare = definition.groups()
            definitions.setdefault(' '.join(label.casefold().split()), angled or bare)
            continue
        # Preserve offsets and code-formatted labels, while hiding bracket
        # syntax inside code examples. Removing code made [`id`](...) vanish.
        prose = inline_prose(line)
        matches = list(LINK.finditer(prose))
        for opening in LINK_START.finditer(prose):
            if not any(m.start() == opening.start() and m.end() >= opening.end()
                       and (m[2] or m[3]) for m in matches):
                unsupported.append({'target':line[opening.start():], 'history':'UNSUPPORTED',
                                    'error':f'Unsupported link syntax at line {i+1}; use a single-line Markdown link'})
        for match in matches:
            label, angled, bare, ref = match.groups()
            if angled or bare:
                references.append((True, angled or bare))
            else:
                start, end = match.span(4 if ref else 1)
                references.append((False, ' '.join(line[start:end].casefold().split())))
    links = [ref if direct else definitions[ref] for direct, ref in references if direct or ref in definitions]
    return heads, links, blocks, opened_fence, comment or bool(html and html.tags), unsupported


def heading_ids(heads):
    ids = {}
    for index, base in heads:
        anchor = base
        n = 0
        while anchor in ids:
            n += 1
            anchor = f'{base}-{n}'
        ids[anchor] = index
    return ids


def record_rows(text, index, blocks):
    lines = text.split('\n')
    fence = index + 1
    while fence < len(lines) and not lines[fence].strip():
        fence += 1
    if fence >= len(lines) or lines[fence].rstrip('\r') != '```jsonl':
        raise ValueError('Missing evidence JSONL fence')
    close = blocks.get(fence)
    # Markdown may be checked out with CRLF. The digest covers LF-framed
    # JSON; the original child bytes, including CR/LF, are escaped inside it.
    rows = [line.removesuffix('\r') for line in lines[fence+1:close]]
    if close is None and rows and not rows[-1]:
        rows.pop()
    return fence, close, rows


def parse_record(text, index, anchor, blocks, declared=None):
    if text.split('\n')[index].rstrip('\r') != f'## {anchor}':
        raise ValueError('Not a generated evidence heading')
    _, close, lines = record_rows(text, index, blocks)
    if close is None:
        return {'history':'INCOMPLETE'}
    if not lines:
        raise ValueError('Empty evidence record')
    end = json.loads(lines[-1])
    if isinstance(end, dict) and end.get('type') == 'incomplete':
        return {'history':'INCOMPLETE'}
    records = [json.loads(line) for line in lines]
    start = records[0]
    if not isinstance(start, dict) or not isinstance(end, dict):
        raise ValueError('Malformed evidence start/end')
    ident, argv = start.get('id'), start.get('argv')
    if (start.get('type') != 'start' or type(start.get('schema')) is not int or start['schema'] != 1
            or not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident) or anchor != PREFIX + ident
            or not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv)
            or not argv[0] or not isinstance(start.get('started_at'), str) or not start['started_at']
            or start.get('cwd') != '.' or end.get('type') != 'end' or type(end.get('command_exit')) is not int
            or not isinstance(end.get('ended_at'), str) or not end['ended_at']):
        raise ValueError('Malformed evidence start/end')
    before, after = start.get('sources'), end.get('sources')
    if (not isinstance(before, dict) or not before or not isinstance(after, dict)
            or before.keys() != after.keys()):
        raise ValueError('Invalid source set')
    for name, value in before.items():
        safe_name(name)
        if value is not None and (not isinstance(value, str) or not SHA.fullmatch(value)):
            raise ValueError('Invalid source fingerprint')
        if after[name] is not None and (not isinstance(after[name], str) or not SHA.fullmatch(after[name])):
            raise ValueError('Invalid closing fingerprint')
    if declared is not None:
        declared.update(safe_name(name) for name in before)
    for item in records[1:-1]:
        if not isinstance(item, dict) or item.get('type') not in ('stdout','stderr') or not isinstance(item.get('data'),str):
            raise ValueError('Malformed output record')
    h = hashlib.sha256()
    for line in lines[:-1]:
        h.update((line + '\n').encode('utf-8'))
    expected = end.pop('sha256', None)
    h.update(json_line(end))
    if expected != h.hexdigest():
        raise ValueError('Evidence digest mismatch')
    return {'history':'RECORDED', 'command_exit':end['command_exit'], 'before':before,
            'source_changes':[n for n in before if before[n] != after[n]]}


def relative_target(source, path):
    if '\\' in path or path.startswith('/') or PureWindowsPath(path).drive or not path.isprintable():
        raise ValueError('Not a local relative reference')
    parts = list(PurePosixPath(source).parent.parts)
    for part in PurePosixPath(path).parts:
        if part == '..':
            if not parts:
                raise ValueError('Reference escapes project')
            parts.pop()
        else:
            parts.append(part)
    return safe_name('/'.join(parts))


def reference_location(document, url):
    if url.scheme or url.netloc or url.query:
        raise ValueError('Unsupported local reference')
    path = relative_target(document, unquote(url.path)) if url.path else document
    return path, unquote(url.fragment)


def record_url(root, log, origin, anchor):
    path = os.path.relpath(root / log, (root / origin).parent).replace(os.sep, '/')
    return f'{quote(path, safe="/")}#{anchor}'


def verify(root, document, *, document_text=None, protected_paths=None):
    document = safe_name(document)
    docs = {}

    def doc(name):
        if name not in docs:
            text = document_text if name == document and document_text is not None else read_markdown(root, name)
            docs[name] = text, markdown(text)
        return docs[name]
    unsupported = doc(document)[1][5]
    if protected_paths is not None and unsupported:
        raise ValueError('Could not establish linked sources: ' + unsupported[0]['error'])
    results = list(unsupported)
    unresolved = []
    for target in doc(document)[1][1]:
        row = {'target':target}
        declared = None
        try:
            url = urlsplit(target)
            if url.scheme in ('http','https','mailto'):
                continue
            helper = unquote(url.fragment).startswith(PREFIX)
            if helper and protected_paths is not None:
                declared = set()
            path, anchor = reference_location(document, url)
            if declared is not None:
                protected_paths.add(path)
            if not anchor:
                checked_stat(root, path)
                row['history'] = 'LINK_OK'
            else:
                text, (heads, _, blocks, _, _, _) = doc(path)
                possible = [(i, name) for i, name in heads if name == anchor]
                resolved = heading_ids(heads).get(anchor)
                if resolved is None:
                    row['history'] = 'MISSING_ANCHOR'
                elif helper and (len(possible) > 1 or (possible and possible[0][0] != resolved)):
                    row['history'] = 'AMBIGUOUS'
                elif not helper:
                    row['history'] = 'LINK_OK'
                else:
                    row.update(parse_record(text, resolved, anchor, blocks, declared))
                    if row['history'] == 'RECORDED':
                        row['sources'] = {}
                        for name, old in row.pop('before').items():
                            try:
                                sha = fingerprint(root, name)
                            except FileNotFoundError:
                                row['sources'][name] = 'MISSING'
                            except (ValueError, OSError) as exc:
                                # A currently unsafe or unreadable path does not erase the finished run.
                                row['sources'][name] = 'CHANGED' if isinstance(exc, ValueError) else 'UNAVAILABLE'
                                row.setdefault('source_errors', {})[name] = str(exc)
                            else:
                                row['sources'][name] = 'MATCH' if old == sha else 'CHANGED'
        except FileNotFoundError:
            row['history'] = 'MISSING_FILE'
        except (ValueError, OSError, UnicodeError) as exc:
            row.update(history='INVALID', error=str(exc))
        if declared is not None:
            if declared:
                protected_paths.update(declared)
            else:
                unresolved.append(f'{target!r}: {row.get("error", row["history"])}')
        results.append(row)
    if unresolved:
        raise ValueError('Could not establish declared sources for ' + ', '.join(unresolved))
    if not results:
        return {'status':'NO_LOCAL_REFERENCES', 'links':[]}, 2
    valid = all(x['history'] in ('LINK_OK','RECORDED') for x in results)
    return {'status':'VERIFIED' if valid else 'UNVERIFIED', 'links':results}, 0 if valid else 2


def selection_claim(target, status, reasons):
    return {'target':target, 'status':status, 'reasons':list(dict.fromkeys(reasons))}


def recorded_selection_claim(root, document, location, rows):
    invalid = []
    blocked = []
    for row in rows:
        if row['history'] != 'RECORDED':
            invalid.append(f'Saved reference: {row["history"]}')
            continue
        if row['command_exit'] != 0:
            blocked.append(f'Historical child exit {row["command_exit"]}')
        blocked.extend(f'{name}: {state}' for name, state in row['sources'].items() if state != 'MATCH')
        if row['source_changes']:
            blocked.append('Recorded start/end differences: ' + ', '.join(row['source_changes']))
    status = 'INVALID' if invalid else 'BLOCKED' if blocked else 'CONFIRMED'
    path, anchor = location
    return selection_claim(record_url(root, path, document, anchor), status, invalid + blocked)


def current_selection(root, document, data, targets):
    automatic = targets == ['auto']
    if 'auto' in targets and not automatic:
        claim = selection_claim('auto', 'INVALID', ['Use --current auto by itself'])
        return {'status':'INVALID', 'claims':[claim]}, 2
    references = {}
    for row in data['links']:
        if row['history'] in ('LINK_OK', 'UNSUPPORTED'):
            continue
        try:
            location = reference_location(document, urlsplit(row['target']))
        except ValueError:
            continue
        references.setdefault(location, []).append(row)

    claims = []
    seen = set()
    for target in (() if automatic else targets):
        try:
            if not target.isprintable() or target != target.strip():
                raise ValueError('Expected a relative record link')
            location = reference_location(document, urlsplit(target))
            _, anchor = location
            if not anchor.startswith(PREFIX) or not IDENTIFIER.fullmatch(anchor[len(PREFIX):]):
                raise ValueError('Target must identify a generated check anchor')
            if location not in references:
                raise ValueError('Generated record target is not linked in the input document')
        except ValueError as exc:
            claims.append(selection_claim(target, 'INVALID', [str(exc)]))
            continue
        if location in seen:
            continue
        seen.add(location)
        claims.append(recorded_selection_claim(root, document, location, references[location]))
    if automatic:
        for location, rows in references.items():
            claim = recorded_selection_claim(root, document, location, rows)
            if claim['status'] == 'CONFIRMED':
                claims.append(claim)

    statuses = {claim['status'] for claim in claims}
    if data['status'] != 'VERIFIED' or 'INVALID' in statuses:
        status, code = 'INVALID', 2
    elif not claims or 'BLOCKED' in statuses:
        status, code = 'BLOCKED', 1
    else:
        status, code = 'CONFIRMED', 0
    return {'status':status, 'claims':claims}, code


def verification_summary(data):
    links = []
    history_counts = {}
    field_only_references = 0
    for row in data['links']:
        history_counts[row['history']] = history_counts.get(row['history'], 0) + 1
        if row['history'] == 'LINK_OK':
            continue
        if (row['history'] == 'RECORDED' and not row['source_changes']
                and all(value == 'MATCH' for value in row['sources'].values())):
            field_only_references += 1
            row = {key:row[key] for key in ('target', 'history', 'command_exit')}
        links.append(row)
    return {'status':data['status'], 'links_checked':len(data['links']),
            'history_counts':history_counts,
            'omissions':{
                'LINK_OK':{'whole_rows':history_counts.get('LINK_OK', 0)},
                'RECORDED':{'whole_rows':0, 'field_only_references':field_only_references,
                            'fields':['source_changes','sources'] if field_only_references else []}},
            'links':links}


def markdown_code(value):
    literal = ''.join(char if char.isprintable() else ascii(char)[1:-1] for char in str(value))
    # The link checker strips HTML comments before it identifies inline code.
    literal = literal.replace('<!--', r'\x3c!--') or '""'
    # GFM splits table cells before parsing inline code.
    literal = literal.replace('|', r'\|')
    width = max((len(run) for run in re.findall(r'`+', literal)), default=0) + 1
    fence = '`' * width
    if literal.strip() and (literal.startswith(('`', ' ')) or literal.endswith(('`', ' '))):
        literal = f' {literal} '
    return f'{fence}{literal}{fence}'


def review_table_row(*cells):
    return '| ' + ' | '.join(cells) + ' |'


def current_selection_rows(selection):
    status = selection['status']
    if status == 'CONFIRMED':
        detail = ("Each selected record's declared files match its recorded start. "
                  'Each selected child exited 0 and the record shows no start/end file differences. ')
    elif status == 'BLOCKED' and not selection['claims']:
        detail = 'No linked records meet the selected file-identity check. '
    else:
        detail = 'Reference or selected-record checks prevent confirmation. '
    detail += 'Whole-scope contract coverage, environment and independence require review.'
    yield review_table_row('Selected record file identities', '—', f'**{status}**', detail)
    for claim in selection['claims']:
        reasons = ', '.join(map(markdown_code, claim['reasons'])) or '—'
        yield review_table_row('Selected record', markdown_code(claim['target']), f'**{claim["status"]}**', reasons)


def verification_report(root, document, origin, data):
    lines = list(REVIEW_TABLE_HEADER)
    seen = set()
    if data['status'] != 'VERIFIED':
        lines.append(review_table_row('Reference check', '—', f'**{data["status"]}**', '—'))
    if 'current_selection' in data:
        lines.extend(current_selection_rows(data['current_selection']))
    for row in data['links']:
        history = row['history']
        if history == 'LINK_OK':
            continue
        if history != 'RECORDED':
            error = markdown_code(row['error']) if 'error' in row else '—'
            lines.append(review_table_row('Saved reference', markdown_code(row['target']), f'**{history}**', error))
            continue
        path, anchor = reference_location(document, urlsplit(row['target']))
        link = f'[{quote(path, safe="/")}#{anchor}]({record_url(root, path, origin, anchor)})'
        sources = ', '.join(f'{markdown_code(name)} {state}' for name, state in row['sources'].items())
        changes = ', '.join(map(markdown_code, row['source_changes'])) or 'none recorded'
        currency = (f'Current files compared with recorded start: {sources}. '
                    f'Recorded start/end differences: {changes}.')
        if 'source_errors' in row:
            diagnostics = ', '.join(f'{markdown_code(name)} {markdown_code(error)}'
                                    for name, error in row['source_errors'].items())
            currency += f' Read diagnostics: {diagnostics}.'
        result = f'Historical child exit {markdown_code(row["command_exit"])}'
        line = review_table_row('Recorded check', link, result, currency)
        if line not in seen:
            lines.append(line)
            seen.add(line)
    if not seen:
        lines.append(review_table_row('Recorded checks', '—', 'No linked check records to report.', '—'))
    return '\n'.join(lines)


def facts_bounds(text):
    visible = set()
    _, _, _, fence, comment, _ = markdown(text, fact_markers=visible)
    marks = [(i, line) for i, line in enumerate(re.finditer(r'[^\n]*\n|[^\n]+$', text))
             if FACTS_MARKER.search(line[0])]
    if not marks:
        if fence or comment:
            raise ValueError('Cannot append facts inside an unclosed Markdown block')
        return None
    if (len(marks) != 2 or {i for i, _ in marks} != visible
            or tuple(line[0].removesuffix('\n').removesuffix('\r') for _, line in marks)
            != (FACTS_START, FACTS_END)):
        raise ValueError('Damaged or hidden evidence facts markers')
    start, end = (line for _, line in marks)
    return start.start(), start.end(), end.start(), end.end()


def report_stat(root, name):
    try:
        info = checked_stat(root, name)
    except FileNotFoundError:
        return None
    if info.st_nlink != 1:
        raise ValueError('Refusing a multiply linked report')
    return info


def report_version(info):
    if info is not None:
        return (info.st_dev, info.st_ino, info.st_size, info.st_mode,
                info.st_mtime_ns, info.st_ctime_ns, info.st_nlink)


def report_parent_stat(root, name):
    parent = PurePosixPath(name).parent.as_posix()
    return root.lstat() if parent == '.' else checked_stat(root, parent, directory=True)


def check_report_version(root, name, previous, parent):
    if (not os.path.samestat(parent, report_parent_stat(root, name))
            or report_version(previous) != report_version(report_stat(root, name))):
        raise ValueError('Report changed while publishing evidence facts')


def replace_report(root, name, text, previous, parent):
    with parent_handle(root, name) as directory:
        if directory is not None and not os.path.samestat(parent, os.fstat(directory)):
            raise ValueError('Report directory changed while publishing evidence facts')
        check_report_version(root, name, previous, parent)
        report = root / name if directory is None else Path(name).name
        scratch = f'.sdd-evidence-{uuid4().hex}.tmp'
        if directory is None:
            scratch = report.parent / scratch
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
        fd = os.open(scratch, flags, 0o600 if previous else 0o666, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(text.encode('utf-8'))
                stream.flush()
                if previous is not None:
                    mode = stat.S_IMODE(previous.st_mode)
                    if hasattr(os, 'fchmod'):
                        os.fchmod(stream.fileno(), mode)
                    else:
                        os.chmod(scratch, mode)
                os.fsync(stream.fileno())
            check_report_version(root, name, previous, parent)
            os.replace(scratch, report, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            os.unlink(scratch, dir_fd=directory)
            raise


def check_protected_paths(root, name, previous, protected):
    report = root / name
    for path in sorted(protected):
        try:
            resolved = (root / path).resolve(strict=False)
        except RuntimeError as exc:
            raise ValueError(f'Cannot resolve linked log or declared source {path!r}') from exc
        if not resolved.is_relative_to(root):
            raise ValueError(f'Linked log or declared source resolves outside the project: {path!r}')
        if os.path.normcase(resolved) == os.path.normcase(report):
            raise ValueError('Refusing to publish into a linked log or declared source')
        try:
            info = resolved.stat()
        except FileNotFoundError:
            # A dangling alias can still name a report that would be created.
            # Treat case variants conservatively when neither leaf exists.
            if previous is None and str(resolved).casefold() == str(report).casefold():
                raise ValueError('Report may alias a missing declared source')
        else:
            if previous is not None and os.path.samestat(info, previous):
                raise ValueError('Report aliases a linked log or declared source')


def publish(root, args):
    name = safe_name(args.report_from)
    document = safe_name(args.document)
    if any(PurePosixPath(path).suffix.lower() != '.md' for path in (name, document)):
        raise ValueError('Input and report must be Markdown files')
    parent = report_parent_stat(root, name)
    previous = report_stat(root, name)
    text = ''
    if previous is not None:
        with opened(root, name) as stream:
            text = stream.read().decode('utf-8')
        # The verifier can recognize a record inside an HTML-wrapped archive.
        if f'## {PREFIX}' in text:
            lines = text.split('\n')
            heads = markdown(text)[0]
            if any(anchor.startswith(PREFIX) and lines[i].rstrip('\r') == f'## {anchor}' for i, anchor in heads):
                raise ValueError('Refusing to publish into a record log')
    bounds = facts_bounds(text)
    input_info = checked_stat(root, document)
    same_document = previous is not None and os.path.samestat(input_info, previous)
    proof = text if same_document else read_markdown(root, document)
    if bounds and same_document:
        start, _, _, after = bounds
        proof = text[:start] + text[after:]
    protected = set()
    data, _ = verify(root, document, document_text=proof, protected_paths=protected)
    check_protected_paths(root, name, previous, protected)
    selection, code = current_selection(root, document, data, [args.current])
    data['current_selection'] = selection
    table = verification_report(root, document, name, data)
    if bounds:
        _, begin, end, _ = bounds
        nl = '\r\n' if text[begin-2:begin] == '\r\n' else '\n'
        replacement = table.replace('\n', nl) + nl
        updated = text[:begin] + replacement + text[end:]
    else:
        first_break = text.find('\n')
        nl = '\r\n' if first_break > 0 and text[first_break-1] == '\r' else '\n'
        gap = ''
        if text and not text.endswith(nl * 2):
            gap = nl if text.endswith('\n') else nl * 2
        updated = text + gap + nl.join((FACTS_START, table.replace('\n', nl), FACTS_END, ''))
    changed = updated != text
    if changed and facts_bounds(updated) is None:
        raise ValueError('Could not place facts in a valid managed section')
    status = selection['status']
    if args.check:
        check_report_version(root, name, previous, parent)
        if code == 0:
            status, code = ('STALE', 1) if changed else ('MATCH', 0)
    elif changed:
        replace_report(root, name, updated, previous, parent)
    else:
        check_report_version(root, name, previous, parent)
    if not args.check and code == 0:
        status = 'PUBLISHED'
    result = {'status':status, 'report':name, 'current_selection':selection,
              'updated':changed and not args.check}
    if args.check:
        result['facts_match'] = not changed
    return result, code


def snapshot(root, names):
    result = {}
    for name in names:
        try:
            result[name] = fingerprint(root, name)
        except FileNotFoundError:
            result[name] = None
    return result


@contextmanager
def orderly_termination():
    if os.name != 'posix':
        yield
        return
    def terminate(signum, frame):
        raise KeyboardInterrupt('Command cancellation (SIGTERM)')
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def capture(argv, root, timeout, output):
    events = Queue(maxsize=32)
    def read_pipe(kind, pipe):
        try:
            with pipe:
                while chunk := os.read(pipe.fileno(), 16384):
                    events.put((kind, chunk))
        except OSError as exc:
            events.put(('error', str(exc)))
        finally:
            events.put((kind, None))

    child = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, shell=False)
    deadline = time.monotonic() + timeout if timeout is not None else None
    try:
        for kind, pipe in [('stdout', child.stdout), ('stderr', child.stderr)]:
            threading.Thread(target=read_pipe, args=(kind, pipe), daemon=True).start()
        closed = 0
        expired = False
        while closed < 2 or child.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                if expired:
                    break  # Descendants may still hold a pipe. Their output is incomplete.
                expired = True
                if child.poll() is None:
                    child.kill()
                deadline = time.monotonic() + 0.5
            try:
                kind, chunk = events.get(timeout=0.05)
            except Empty:
                continue
            if kind == 'error':
                raise OSError(chunk)
            if chunk is None:
                closed += 1
            else:
                output(kind, chunk)
        if expired:
            raise TimeoutError('Command or output capture exceeded timeout')
        return child.wait()
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()


def record(root, args):
    log, origin = safe_name(args.log), safe_name(getattr(args, 'from'))
    if any(PurePosixPath(n).suffix.lower() != '.md' for n in (log, origin)):
        raise ValueError('Log and link origin must be Markdown files')
    check_link_origin(root, origin)
    names = [safe_name(x) for x in args.source]
    if len(set(names)) != len(names) or log in names:
        raise ValueError('Sources must be distinct and separate from the log')
    if not IDENTIFIER.fullmatch(args.id):
        raise ValueError('Use a lowercase ASCII record ID (letters, digits, hyphens)')
    if not args.argv or args.argv[0] != '--' or len(args.argv) < 2:
        raise ValueError('Expected -- followed by the authorized command argv')
    if args.timeout is not None and (not math.isfinite(args.timeout) or args.timeout <= 0):
        raise ValueError('Timeout must be a positive finite number')
    argv = args.argv[1:]
    anchor = PREFIX + args.id
    link = f'[{anchor}]({record_url(root, log, origin, anchor)})'
    with opened(root, log, append=True) as stream, locked(stream):
        stream.seek(0)
        observed = os.fstat(stream.fileno())
        def check_log():
            info = checked_stat(root, log)
            if info.st_nlink != 1 or not os.path.samestat(info, observed):
                raise ValueError('Log path replaced or linked during recording')
            return info

        def append(data):
            nonlocal observed
            try:
                info = check_log()
            except (OSError, ValueError) as exc:
                raise ValueError('Log path replaced or unavailable') from exc
            if (info.st_size, info.st_mtime_ns) != (observed.st_size, observed.st_mtime_ns):
                raise ValueError('Log modified by another writer during recording')
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            observed = os.fstat(stream.fileno())
            check_log()

        text = stream.read().decode('utf-8')
        heads, _, blocks, unfinished, comment, _ = markdown(text)
        if comment:
            raise ValueError('Unclosed Markdown comment')
        if anchor in heading_ids(heads) or any(key == anchor for _, key in heads):
            raise ValueError('Record ID already exists; use a new ID for a new observation')
        before = snapshot(root, names)
        if unfinished:
            if not heads or not heads[-1][1].startswith(PREFIX):
                raise ValueError('Unclosed Markdown fence')
            last_line, last_anchor = heads[-1]
            fence, _, rows = record_rows(text, last_line, blocks)
            start = json.loads(rows[0]) if rows else {}
            if (fence != unfinished[0] or not isinstance(start, dict) or start.get('schema') != 1
                    or start.get('type') != 'start' or last_anchor != PREFIX+str(start.get('id'))):
                raise ValueError('Unclosed Markdown fence outside a recognized recorder entry')
            append(b'\n' + json_line({'type':'incomplete','reason':'Unsealed prior invocation; exit unknown',
                                      'observed_at':now()}) + b'```\n')
        start = json_line({'type':'start','schema':1,'id':args.id,'started_at':now(),'cwd':'.',
                           'argv':argv,'sources':before})
        append(f'\n\n## {anchor}\n\n```jsonl\n'.encode('ascii') + start)
        h = hashlib.sha256(start)
        tails = {'stdout': b'', 'stderr': b''}
        def output(kind, chunk):
            data = json_line({'type': kind, 'data': chunk.decode('utf-8', 'surrogateescape')})
            append(data)
            h.update(data)
            tails[kind] = (tails[kind] + chunk[-4096:])[-4096:]

        def output_tails():
            return {kind + '_tail': chunk.decode('utf-8', 'surrogateescape') for kind, chunk in tails.items()}
        try:
            with orderly_termination():
                code = capture(argv, root, args.timeout, output)
            after = snapshot(root, names)
        except (OSError, ValueError, KeyboardInterrupt) as exc:
            reason = str(exc) or type(exc).__name__
            append(json_line({'type':'incomplete','observed_at':now(),'reason':reason}) + b'```\n')
            return {'status':'INCOMPLETE','link':link,'error':reason, **output_tails()}, 2
        end = {'type':'end','ended_at':now(),'command_exit':code,'sources':after}
        h.update(json_line(end))
        end['sha256'] = h.hexdigest()
        append(json_line(end) + b'```\n')
        changes = [name for name in names if before[name] != after[name]]
        return {'status':'RECORDED','command_exit':code,'source_changes':changes,'link':link, **output_tails()}, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    writer = commands.add_parser('record')
    reader = commands.add_parser('verify')
    publisher = commands.add_parser('publish')
    for tool in (reader, writer, publisher):
        tool.add_argument('--root', required=True)
    for field in ('log','id','from'):
        writer.add_argument('--'+field, required=True)
    writer.add_argument('--source', action='append', required=True)
    writer.add_argument('--timeout', type=float)
    writer.add_argument('argv', nargs=argparse.REMAINDER)
    reader.add_argument('--document', required=True)
    reader.add_argument('--current', metavar='TARGET', action='append',
                        help='Check a saved record link for current file identity, or select matches with auto')
    formats = reader.add_mutually_exclusive_group()
    formats.add_argument('--summary', action='store_true',
                         help='Compact normal links and matching sources; retain record exits and diagnostics')
    formats.add_argument('--report-from', metavar='DOCUMENT',
                         help='Print Markdown evidence linked from this project document location')
    publisher.add_argument('--document', required=True)
    publisher.add_argument('--report-from', metavar='REPORT', required=True)
    publisher.add_argument('--current', choices=('auto',), default='auto')
    publisher.add_argument('--check', action='store_true',
                           help='Compare managed facts without writing any files')
    args = parser.parse_args()
    report_origin = getattr(args, 'report_from', None)
    current_targets = getattr(args, 'current', None)
    report = None
    try:
        root = Path(args.root).resolve(strict=True)
        if args.action == 'record':
            data, status = record(root, args)
        elif args.action == 'publish':
            data, status = publish(root, args)
        else:
            if report_origin is not None:
                origin = safe_name(report_origin)
                if PurePosixPath(origin).suffix.lower() != '.md':
                    raise ValueError('Report link origin must be a Markdown file')
                check_link_origin(root, origin)
            data, status = verify(root, args.document)
            if current_targets:
                selection, status = current_selection(root, safe_name(args.document), data, current_targets)
            if args.summary:
                data = verification_summary(data)
            if current_targets:
                data['current_selection'] = selection
            if report_origin is not None:
                report = verification_report(root, safe_name(args.document), origin, data)
    except (OSError, ValueError, UnicodeError) as exc:
        if args.action == 'publish':
            print(json.dumps({'status':'INVALID', 'report':args.report_from,
                              'current_selection':None, 'updated':False, 'error':str(exc)}, ensure_ascii=True))
            return 2
        data, status = {'status':'ERROR','error':str(exc)}, 2
        if current_targets:
            claims = [selection_claim(target, 'INVALID', ['Reference check could not complete'])
                      for target in current_targets]
            data['current_selection'] = {'status':'INVALID', 'claims':claims}
        if report_origin is not None:
            lines = [*REVIEW_TABLE_HEADER, review_table_row('Reference check', '—', '**ERROR**', markdown_code(exc))]
            if current_targets:
                lines.extend(current_selection_rows(data['current_selection']))
            report = '\n'.join(lines)
    if report is None:
        print(json.dumps(data, ensure_ascii=True))
    else:
        sys.stdout.buffer.write((report + '\n').encode('utf-8'))
    return status


if __name__ == '__main__':
    sys.exit(main())
