"""Offline diagnostics over the saved project. No command or renderer is invoked."""
from collections import Counter, defaultdict, deque
from functools import lru_cache
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import urlsplit, unquote


# Markdown subset adapted from the bundled sdd-implement-slice evidence.py.
# Keep a frozen copy here so replay only depends on evaluator source.
FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})(.*)$')
HEADING = re.compile(r'^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$')
QUOTE = re.compile(r'^ {0,3}> ?')
LIST_ITEM = re.compile(r'^ {0,3}(?:[-+*]|[0-9]{1,9}[.)])(?:( +)|$)')
THEMATIC = re.compile(r'^ {0,3}(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$')
DESTINATION = r'(?:<([^>\n]+)>|((?:[^\s()]|\([^\s()]*\))+))'
TITLE = r'(?:"[^"\n]*"|\x27[^\x27\n]*\x27|\([^()\n]*\))'
LINK = re.compile(r'(?<![!\\])\[([^\]\n]*)\](?:\(' + DESTINATION +
                  r'(?:[ \t]+' + TITLE + r')?[ \t]*\)|\[([^\]\n]*)\])?')
DEFINITION = re.compile(r'^ {0,3}\[([^\]\n]+)\]:[ \t]*' + DESTINATION +
                        r'(?:[ \t]+(?:"[^"]*"|\x27[^\x27]*\x27|\([^)]*\)))?[ \t]*$')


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


def inline_prose(line, *, hide_code=False):
    """Mask code spans or just their brackets, preserving source offsets."""
    runs = list(re.finditer(r'`+', line))
    next_equal, last = {}, {}
    for index in reversed(range(len(runs))):
        width = len(runs[index][0])
        next_equal[index] = last.get(width)
        last[width] = index
    parts, cursor = [], 0
    for index, opening in enumerate(runs):
        start = opening.start()
        if start < cursor or next_equal[index] is None:
            continue
        before = start
        while before > 0 and line[before - 1] == '\\':
            before -= 1
        if (start - before) % 2:
            continue
        end = runs[next_equal[index]].end()
        span = line[start:end]
        masked = re.sub(r'[^\n]', ' ', span) if hide_code else span.replace('[', '\x00').replace(']', '\x00')
        parts.extend((line[cursor:start], masked))
        cursor = end
    return ''.join(parts) + line[cursor:]



def visible_markdown_lines(text, *, skip_quotes=False):
    opened_fence = None
    comment = False
    containers = []
    paragraph = False
    for i, line in enumerate(text.split('\n')):
        line, depth = continue_containers(line.rstrip('\r').expandtabs(4), containers)
        if depth < len(containers):
            # A fenced block in a list or quote ends when its container ends.
            del containers[depth:]
            opened_fence = None
        elif opened_fence:
            delimiter = opened_fence
            match = FENCE.match(line)
            if match and match[1][0] == delimiter[0] and len(match[1]) >= len(delimiter) and not match[2].strip():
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
            opened_fence = match[1]
            paragraph = False
            continue

        heading = HEADING.match(line)
        paragraph = bool(line.strip()) and not heading and not THEMATIC.fullmatch(line) and not DEFINITION.fullmatch(line)
        if not skip_quotes or None not in containers:
            yield i + 1, line


def inline_markdown_lines(text, *, hide_code=False, skip_quotes=False):
    # Code spans can cross newlines in the same paragraph in the frozen artifacts.
    def emit(block):
        prose = inline_prose('\n'.join(line for _, line in block), hide_code=hide_code).split('\n')
        return ((number, line, visible) for (number, line), visible in zip(block, prose))

    block = []
    for number, line in visible_markdown_lines(text, skip_quotes=skip_quotes):
        if block and (number != block[-1][0] + 1 or not line.strip() or HEADING.match(line)):
            yield from emit(block)
            block.clear()
        block.append((number, line))
        if HEADING.match(line) or not line.strip():
            yield from emit(block)
            block.clear()
    yield from emit(block)


class _HtmlAnchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = Counter()
        self.complete = True

    def handle_starttag(self, tag, attrs):
        self.anchors.update({value for name, value in attrs
                             if value and (name == 'id' or (tag == 'a' and name == 'name'))})

    def unknown_decl(self, data):
        self.complete = False


def _markdown(text):
    anchors, definitions, links = set(), {}, []
    duplicates = set()
    previous = None
    for number, line, prose in inline_markdown_lines(text):
        heading = HEADING.match(line)
        title = heading[1] if heading else None
        if previous and previous[0] == number - 1 and re.fullmatch(r' {0,3}(?:=+|-+)[ \t]*', line):
            title = previous[1]
        previous = (number, line) if line.strip() and not heading and not line.lstrip().startswith(('#', '>', '-', '*')) else None
        if title:
            base = slug(title)
            anchor = base
            if base in anchors:
                duplicates.add(base)
            suffix = 0
            while anchor in anchors:
                suffix += 1
                anchor = f'{base}-{suffix}'
            anchors.add(anchor)
        definition = DEFINITION.fullmatch(line)
        if definition:
            definitions.setdefault(' '.join(definition[1].casefold().split()), definition[2] or definition[3])
            continue
        for match in LINK.finditer(prose):
            label, angled, bare, ref = match.groups()
            if angled or bare:
                links.append((number, label, 'direct', angled or bare))
            elif prose[match.end():].startswith('('):
                links.append((number, label, 'unsupported', line[match.start():]))
            else:
                key = ' '.join((ref or label).casefold().split())
                links.append((number, label, 'definition', key))
    html_complete = True
    if '<' in text:
        html = _HtmlAnchors()
        try:
            html.feed('\n'.join(prose for _, _, prose in inline_markdown_lines(text, hide_code=True)))
            html.close()
        except (AssertionError, ValueError):
            html.complete = False
        html_complete = html.complete
        duplicates.update(value for value, count in html.anchors.items() if count > 1 or value in anchors)
        anchors.update(html.anchors)
    return anchors, [(number, label, 'direct', definitions[target]) if kind == 'definition'
                     else (number, label, kind, target) for number, label, kind, target in links
                     if kind != 'definition' or target in definitions], duplicates, html_complete


ROLE_NAMES = {'spec': ('spec', 'specification', 'requirements', '需求规格', '需求契约'),
              'prd': ('prd', 'prd-draft'),
              'plan': ('plan', 'architecture', 'technical plan', '技术方案'),
              'tasks': ('tasks', 'slices', 'iterations', '任务清单'),
              'reports': ('report', 'evidence', 'verification', 'convergence', '报告')}
ID = re.compile(r'\b(?:FR-\d{3}|AC-\d{3}\.\d+)\b', re.ASCII)
DIGEST = re.compile('[a-f0-9]{64}')
MD = {'.md', '.markdown'}
MAX_FILES = 4096
MAX_BYTES = 4 * 1024 * 1024
IGNORE_DIRS = {'.git', '.venv', '.pytest_cache', '__pycache__', 'node_modules', 'venv'}


def _role(label):
    label = label.strip(' `*_').casefold()
    return next((role for role, names in ROLE_NAMES.items() if label in names), None)


def _relative(name, parent=None):
    """Source identities are root-relative; only Markdown targets may climb in-tree."""
    if (not isinstance(name, str) or not name or not name.isprintable() or '\\' in name
            or PureWindowsPath(name).drive or name.startswith('/')):
        raise ValueError
    parts = list(parent.parts) if parent is not None else []
    for part in Path(name).parts:
        if part == '..':
            if parent is None or not parts:
                raise ValueError
            parts.pop()
        else:
            parts.append(part)
    if not parts:
        raise ValueError
    return '/'.join(parts)


def _target(source, target):
    if PureWindowsPath(target).drive and not target.startswith('//'):
        return None, None, 'UNSAFE_PATH'
    try:
        url = urlsplit(target)
        if url.scheme in ('http', 'https', 'mailto') or url.netloc:
            return None, None, 'EXTERNAL'
        if url.scheme or url.query:
            return None, None, 'UNSUPPORTED'
        name = _relative(unquote(url.path), Path(source).parent) if url.path else source
        return name, unquote(url.fragment), None
    except ValueError:
        return None, None, 'UNSAFE_PATH'


def _inventory(root, gaps):
    found = []
    total = 0
    def walk_error(exc):
        gaps.add('directory unreadable')
    for base, dirs, names in os.walk(root, followlinks=False, onerror=walk_error):
        dirs[:] = sorted(n for n in dirs if n not in IGNORE_DIRS and not n.startswith('.git'))
        total += len(dirs) + len(names)
        if total > MAX_FILES:
            gaps.add('project inventory limit')
            break
        for name in sorted(names):
            path = Path(base, name)
            if path.suffix.casefold() in MD | {'.json'}:
                found.append(path.relative_to(root).as_posix())
    return found


def _recorder_sources(name, text, gaps):
    # Only the existing recorder's heading + completed, self-digested JSONL format.
    # A matching digest binds these stored fields; it does not witness execution.
    if '## sdd-check-' not in text:
        return
    lines = text.splitlines()
    for number, visible in visible_markdown_lines(text):
        heading = re.fullmatch(r'## sdd-check-([a-z0-9][a-z0-9-]{0,79})', visible)
        if not heading or lines[number - 1] != visible:
            continue
        opening = number
        while opening < len(lines) and not lines[opening].strip():
            opening += 1
        if opening >= len(lines) or lines[opening] != '```jsonl':
            continue
        try:
            closing = lines.index('```', opening + 1)
            rows = lines[opening + 1:closing]
            start, end = json.loads(rows[0]), json.loads(rows[-1])
            if not isinstance(start, dict) or not isinstance(end, dict):
                raise ValueError
            if (start.get('type') != 'start' or start.get('schema') != 1 or start.get('id') != heading[1]
                    or end.get('type') != 'end' or type(end.get('command_exit')) is not int):
                raise ValueError
            before, after = start.get('sources'), end.get('sources')
            if not isinstance(before, dict) or not isinstance(after, dict) or before.keys() != after.keys():
                raise ValueError
            expected = end.pop('sha256', None)
            closing_line = json.dumps(end, ensure_ascii=True, separators=(',', ':'))
            digest = hashlib.sha256(('\n'.join(rows[:-1] + [closing_line]) + '\n').encode()).hexdigest()
            if digest != expected:
                raise ValueError
        except (ValueError, IndexError, RecursionError):
            gaps.add(f'incomplete or invalid recorder identity: {name}:{number}')
            continue
        for phase, identities in (('start', before), ('end', after)):
            for path, sha in identities.items():
                yield f'{heading[1]}@{number}', {'path': path, 'sha256': sha}, phase


def inspect_trace(project, *, artifact_paths=None, starter_hashes=None):
    """Inspect scoped artifacts and their Markdown targets, preserving uncertainty."""
    root = Path(project).absolute()
    gaps = set()
    candidates = {role: defaultdict(set) for role in ROLE_NAMES}
    observations = []
    if root.is_symlink() or not root.is_dir():
        gaps.add('project directory unavailable')
        inventory = []
    else:
        root = root.resolve()
        inventory = _inventory(root, gaps)
    incomplete_inventory = bool(gaps)
    rejected = {}
    observation_gaps = set()

    @lru_cache(maxsize=None)
    def locate(name):
        try:
            if 'project directory unavailable' in gaps:
                return None, 'UNAVAILABLE'
            path = (root / _relative(name)).resolve()
            if not path.is_relative_to(root):
                return None, 'UNSAFE_PATH'
            if not path.is_file():
                return None, 'MISSING_FILE' if not path.exists() else 'NOT_FILE'
            return path, 'FOUND'
        except (ValueError, RuntimeError, OSError):
            return None, 'UNSAFE_PATH'

    @lru_cache(maxsize=None)
    def document(name):
        path, _ = locate(name)
        if path is None:
            return None
        try:
            with path.open('rb') as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) <= MAX_BYTES:
                return data.decode('utf-8')
        except (ValueError, OSError):
            pass
        target_gaps = observation_gaps if Path(name).suffix.casefold() == '.json' else gaps
        target_gaps.add(f'unreadable or oversized document: {name}')
        return None

    @lru_cache(maxsize=None)
    def fingerprint(name):
        path, _ = locate(name)
        if path is not None:
            try:
                with path.open('rb') as stream:
                    digest = hashlib.sha256()
                    for block in iter(lambda: stream.read(65536), b''):
                        digest.update(block)
                    return digest.hexdigest()
            except OSError:
                pass
        return None

    def add(role, name, source):
        if role in candidates and isinstance(name, str):
            candidates[role][name].add(source)

    def observe(name, identity, source, recorded_state=None):
        if not isinstance(source, dict) or not isinstance(source.get('path'), str):
            return
        saved = source.get('sha256')
        current = fingerprint(source['path'])
        state = 'UNKNOWN'
        if isinstance(saved, str) and DIGEST.fullmatch(saved) and current:
            state = 'CURRENT' if saved == current else 'STALE'
        observations.append({'record': name, 'identity': identity, 'recorded_state': recorded_state,
                             'path': source['path'], 'saved_sha256': saved, 'current_sha256': current,
                             'state': state})

    for role, values in (artifact_paths or {}).items():
        for name in values if isinstance(values, (list, tuple)) else [values]:
            add(role, name, 'explicit mapping')

    maps = []
    documents = set()
    for name in inventory:
        path = Path(name)
        base, stem = path.name.casefold(), path.stem.casefold()
        if path.suffix.casefold() in MD:
            if len(path.parts) == 1 or path.parts[0].casefold() in ('design', 'docs', 'handoff', 'evidence', 'reports'):
                documents.add(name)
            if base in ('agents.md', 'agent.md') or name.casefold() == 'readme.md':
                maps.append(name)
            role = _role(stem)
            if role and (len(path.parts) == 1 or path.parts[0].casefold() in ('docs', 'design')):
                add(role, name, 'filename')
            elif any(p.casefold() in ('evidence', 'reports', 'reviews', 'handoff') for p in path.parts[:-1]):
                add('reports', name, 'evidence/report directory')
            continue
        content = document(name)
        try:
            record = json.loads(content) if content is not None else {}
        except (ValueError, RecursionError):
            if base.startswith(('observation', 'contract-receipt')) or base in ('snapshot.json', 'loop.json'):
                observation_gaps.add(f'unreadable JSON: {name}')
            continue
        if not isinstance(record, dict):
            continue

        items = record.get('items')
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and isinstance(item.get('sources'), list):
                    for ref in item['sources']:
                        observe(name, item.get('id'), ref, item.get('state'))
        if base.endswith('.receipt.json') and isinstance(record.get('artifact'), str):
            for key, entry in [('artifact', record)] + [(k, record.get(k)) for k in ('spec', 'plan', 'tasks')]:
                if isinstance(entry, dict) and isinstance(entry.get('artifact'), str):
                    artifact = entry['artifact']
                    observe(name, key, {'path': artifact, 'sha256': entry.get('sha256')}, entry.get('status'))
                    role = _role(Path(artifact).stem) if key == 'artifact' else key
                    add(role, artifact, name)
        contracts = record.get('contracts')
        if contracts is None and base.startswith('contract-receipt'):
            contracts = record
        if not isinstance(contracts, dict):
            continue
        for key in ('spec', 'plan', 'tasks', 'tasks_snapshot'):
            ref = contracts.get(key)
            if isinstance(ref, dict):
                add('tasks' if key == 'tasks_snapshot' else key, ref.get('path'), name)
                observe(name, key, ref)
        # Closed-loop records bind report identities at stages and per-slice receipts.
        for stage in ('verification', 'review', 'finish', 'learning'):
            entry = record.get(stage)
            if isinstance(entry, dict) and isinstance(entry.get('report'), dict):
                ref = entry['report']
                observe(name, stage + '.report', ref)
                add('reports', ref.get('path'), name)
        slices = record.get('slices')
        for item in slices if isinstance(slices, list) else []:
            receipt = item.get('receipt') if isinstance(item, dict) else None
            if isinstance(receipt, dict) and isinstance(receipt.get('report'), dict):
                ref = receipt['report']
                observe(name, item.get('id'), ref)
                add('reports', ref.get('path'), name)
        inputs = record.get('inputs')
        if isinstance(inputs, dict):
            for key, saved in inputs.items():
                observe(name, 'inputs', {'path': key, 'sha256': saved})

    @lru_cache(maxsize=None)
    def parsed(name):
        return _markdown(document(name) or '')

    def declaration(role, target, source, line):
        if role is None:
            return
        name, _, state = _target(source, target)
        if state:
            rejected[role, target] = state
            name = target
        add(role, name, f'{source}:{line}')

    for source in maps:
        lines = (document(source) or '').splitlines()
        for number, label, kind, target in parsed(source)[1]:
            if kind != 'direct':
                continue
            role = _role(label)
            if role is None:
                # A map may label the role before a link with its own descriptive text.
                field = re.match(r'^\s*(?:[-*|]\s*)?([\w -]+?)\s*[:：|]\s*\[', lines[number - 1])
                role = _role(field[1]) if field else None
            declaration(role, target, source, number)
        for number, line in visible_markdown_lines(document(source) or ''):
            field = re.match(r'^\s*(?:[-*|]\s*)?([\w -]+?)\s*[:：|]\s*`([^`]+\.md)`', line, re.I)
            if field:
                declaration(_role(field[1]), field[2], source, number)

    discovery = {}
    for role, entries in candidates.items():
        rows = []
        for name, provenance in sorted(entries.items()):
            path, state = (None, rejected[role, name]) if (role, name) in rejected else locate(name)
            if path and (path.suffix.casefold() not in MD or Path(name).suffix.casefold() not in MD
                         or document(name) is None):
                state = 'UNREADABLE'
            rows.append({'path': name, 'state': state, 'provenance': sorted(provenance)})
        paths = [row['path'] for row in rows if row['state'] == 'FOUND']
        if role != 'reports' and len(rows) > 1:
            state = 'CONFLICT'
        elif rows and len(paths) != len(rows):
            state = 'UNRESOLVED'
        else:
            state = 'FOUND' if paths else 'ABSENT'
        discovery[role] = {'state': state, 'paths': paths, 'candidates': rows}

    scoped = sorted({n for info in discovery.values() for n in info['paths']})
    baseline = {}
    known_starter = isinstance(starter_hashes, dict)
    for name in scoped:
        current = fingerprint(name)
        saved = starter_hashes.get(name) if known_starter else None
        state = 'UNKNOWN'
        if known_starter and current:
            if name not in starter_hashes:
                state = 'ADDED'
            elif isinstance(saved, str) and DIGEST.fullmatch(saved):
                state = 'MATCH' if saved == current else 'CHANGED'
        baseline[name] = {'state': state, 'saved_sha256': saved, 'current_sha256': current}

    spec = discovery['spec']
    ids = set(ID.findall(document(spec['paths'][0]) or '')) if spec['state'] == 'FOUND' else set()
    downstream = {n for role in ('plan', 'tasks', 'reports') for n in discovery[role]['paths']}
    mentioned = ids.intersection(token for name in downstream - set(spec['paths'])
                                 for token in ID.findall(document(name) or ''))
    uncertain = incomplete_inventory or any(discovery[role]['state'] in ('CONFLICT', 'UNRESOLVED')
                            for role in ('spec', 'plan', 'tasks', 'reports'))
    ratio = round(len(mentioned) / len(ids), 4) if ids and not uncertain else None
    mention_state = 'UNKNOWN' if uncertain else 'MEASURED' if ids else 'NOT_APPLICABLE'

    queue = deque(sorted(set(scoped + maps) | documents))
    visited, links = set(), []
    while queue:
        source = queue.popleft()
        path, _ = locate(source)
        if path is None or path.suffix.casefold() not in MD:
            continue
        identity = (path, (root / source).parent.resolve())
        if identity in visited:
            continue
        if len(visited) >= MAX_FILES:
            gaps.add('linked document limit')
            break
        visited.add(identity)
        for record_id, ref, phase in _recorder_sources(source, document(source) or '', observation_gaps):
            observe(source, record_id, ref, phase)
        for number, _, kind, target in parsed(source)[1]:
            name, anchor, state = _target(source, target)
            if kind != 'direct':
                state = 'UNSUPPORTED'
            if state is None:
                path, state = locate(name)
                if path is not None:
                    state = 'LINK_OK'
                    if Path(name).suffix.casefold() in MD and path.suffix.casefold() in MD:
                        if document(name) is None:
                            state = 'UNAVAILABLE'
                        else:
                            queue.append(name)
                            if anchor and anchor not in parsed(name)[0]:
                                state = 'MISSING_ANCHOR' if parsed(name)[3] else 'UNSUPPORTED_ANCHOR'
                            elif anchor.startswith('sdd-check-') and anchor in parsed(name)[2]:
                                state = 'AMBIGUOUS_ANCHOR'
                    elif anchor:
                        state = 'UNSUPPORTED_ANCHOR'
            links.append({'source': source, 'line': number, 'target': target, 'path': name,
                          'anchor': anchor, 'state': state})

    counts = dict(Counter(row['state'] for row in links))
    broken = {'MISSING_FILE', 'MISSING_ANCHOR', 'NOT_FILE', 'UNSAFE_PATH'}
    if counts.keys() & broken:
        ref_state = 'BROKEN'
    elif gaps or counts.keys() - {'LINK_OK', 'EXTERNAL'}:
        ref_state = 'UNKNOWN'
    else:
        ref_state = 'RESOLVED' if 'LINK_OK' in counts else 'NO_LOCAL_REFERENCES'
    return {
        'artifact_discovery': discovery,
        'id_mentions': {'state': mention_state, 'ids': sorted(ids), 'mentioned': sorted(mentioned),
                        'missing': sorted(ids - mentioned), 'ratio': ratio},
        'markdown_references': {'state': ref_state, 'counts': counts, 'links': links},
        'baseline': {'starter_manifest': 'KNOWN' if known_starter else 'UNKNOWN', 'files': baseline},
        'saved_observations': {'state': 'AVAILABLE' if observations else 'UNKNOWN', 'sources': observations},
        'inspection_gaps': sorted(gaps | observation_gaps),
    }
