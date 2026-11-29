#!/usr/bin/env python3
"""Validate and export the explicit public package without inference or private state."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import zipfile

SKILL_FILES = [
    'SKILL.md', 'README.md', 'LICENSE', 'agents/openai.yaml',
    'references/capabilities.md', 'references/examples.md', 'references/host.md',
    'references/runtime.md', 'references/active-chat.md', 'scripts/install.py',
    'scripts/active_chat.py', 'scripts/routing_policy.py', 'references/routing-policy.md', 'scripts/continuation.py', 'references/continuation.md', 'templates/handoff.md',
]
PUBLIC_FILES = [
    'README.md', 'LICENSE', '.gitattributes', '.gitignore', '.github/workflows/ci.yml',
    'scripts/build_release.py', 'tests/test_install.py', 'tests/test_release.py', 'tests/test_active_chat.py', 'tests/test_continuation.py', 'tests/test_routing_policy.py',
    'tests/test_model_switcher_handoff.py', 'tests/test_cli_0166_readback.py',
    'validation/REPORT.md', 'validation/cases.json', 'validation/evaluator.json',
    'validation/model-grades.md', 'validation/model-grades-v2.md',
    'validation/live-observations.json', 'validation/dependency-hashes.json',
    'validation/final-skill-hashes.json', 'validation/baseline-package-check.json',
    'validation/baseline-suite.json', 'validation/candidate-suite.json',
    'validation/candidate-v2-suite.json', 'validation/native-checks.json',
    'validation/manual-real-check.json', 'validation/manual-real-review.md',
    'validation/active-chat-check.json', 'validation/active-chat-review.md',
    'validation/global-defaults-check.json', 'validation/global-defaults-review.md',
]


def files(root):
    return [Path(x) for x in sorted(PUBLIC_FILES + ['model-switcher/' + x for x in SKILL_FILES])]


def validate(root):
    """Capture allowlisted bytes and validate exactly what will be exported."""
    content = {}
    for rel in files(root):
        p = root / rel
        if not p.is_file() or any(q.is_symlink() for q in [p] + list(p.parents)):
            raise ValueError('Missing or symlinked export path: ' + str(rel))
        data = p.read_bytes()
        if re.search(rb'/(?:Users|home)/[A-Za-z0-9_]', data):
            raise ValueError('Personal absolute path in public file: ' + str(rel))
        if re.search(rb'\bsk-[A-Za-z0-9]{24,}', data):
            raise ValueError('Credential-like content in public file: ' + str(rel))
        content[rel] = data
    skill = Path('model-switcher')
    text = content[skill / 'SKILL.md'].decode('utf-8')
    front = text.split('---', 2)[1]
    if not re.search(r'^name: model-switcher$', front, re.M):
        raise ValueError('Skill name mismatch')
    description = re.search(r'^description: (.+)$', front, re.M)
    if not description or not 1 <= len(description[1]) <= 1024:
        raise ValueError('Invalid discovery description')
    if b'allow_implicit_invocation: true' not in content[skill / 'agents/openai.yaml']:
        raise ValueError('Implicit invocation metadata missing')
    license_text = content[Path('LICENSE')]
    if not license_text.startswith(b'MIT License\n') or license_text != content[skill / 'LICENSE']:
        raise ValueError('MIT notices missing or inconsistent')
    recorded_hashes = json.loads(content[Path('validation/final-skill-hashes.json')])
    actual_hashes = {name: hashlib.sha256(content[skill / name]).hexdigest() for name in SKILL_FILES}
    if recorded_hashes != actual_hashes:
        raise ValueError('Current skill hashes differ from validation/final-skill-hashes.json')
    for rel, data in content.items():
        if rel.suffix != '.md':
            continue
        for target in re.findall(r'\]\(([^)]+)\)', data.decode('utf-8')):
            target = target.strip('<>').split('#', 1)[0]
            if not target or '://' in target:
                continue
            resolved = (root / rel.parent / target).resolve()
            try:
                exported = resolved.relative_to(root.resolve())
            except ValueError:
                raise ValueError('Link escapes export: ' + str(rel))
            if exported not in content:
                raise ValueError('Link target not exported: ' + str(rel) + ': ' + target)
    return content


def build(root, output, *, destination=None):
    content = validate(root)
    if destination is not None:
        _write_export(content, destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.model-switcher-release-', dir=output.parent) as directory:
        staged = Path(directory) / output.name
        with zipfile.ZipFile(staged, 'w', zipfile.ZIP_DEFLATED) as archive:
            for rel, data in content.items():
                info = zipfile.ZipInfo(rel.as_posix(), date_time=(2026, 10, 26, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(info, data)
        data = staged.read_bytes()
        staged.replace(output)
    return {'artifact': output.name, 'files': len(content), 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest()}


def export(root, destination):
    _write_export(validate(root), destination)


def _write_export(content, destination):
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Public export destination must be empty')
    for rel, data in content.items():
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('dist/model-switcher-0.5.5.zip'))
    parser.add_argument('--export-dir', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    destination = args.export_dir.resolve() if args.export_dir else None
    print(json.dumps(build(root, args.output.resolve(), destination=destination), indent=2))


if __name__ == '__main__':
    main()
