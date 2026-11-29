import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release', ROOT / 'scripts/build_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def test_archive_and_export_use_the_same_validated_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / 'source'
            release.export(ROOT, source)
            rel = 'model-switcher/README.md'
            readme = source / rel
            original = readme.read_bytes()
            validate = release.validate

            def edit_after_validation(path):
                content = validate(path)
                readme.write_bytes(original + b'\nEdited after validation.\n')
                return content

            output, destination = root / 'release.zip', root / 'public'
            with mock.patch.object(release, 'validate', side_effect=edit_after_validation) as validator:
                release.build(source, output, destination=destination)
            validator.assert_called_once_with(source)
            self.assertNotEqual(readme.read_bytes(), original)
            self.assertEqual((destination / rel).read_bytes(), original)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(archive.read(rel), original)

    def test_hash_manifest_must_match_current_skill_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            release.export(ROOT, root)
            readme = root / 'model-switcher/README.md'
            readme.write_text(readme.read_text() + '\nEdited source.\n')
            with self.assertRaisesRegex(ValueError, 'Current skill hashes differ'):
                release.build(root, root / 'release.zip')
            self.assertFalse((root / 'release.zip').exists())

    def test_incomplete_build_preserves_existing_archive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            output = root / 'release.zip'
            release.build(ROOT, output)
            original = output.read_bytes()
            with mock.patch.object(zipfile.ZipFile, 'writestr', side_effect=OSError('synthetic write failure')):
                with self.assertRaisesRegex(OSError, 'synthetic write failure'):
                    release.build(ROOT, output)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(list(root.iterdir()), [output])

    def test_repeatable_public_archive_excludes_private_state(self):
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory).resolve()
            a, b = temp / 'a.zip', temp / 'b.zip'
            first = release.build(ROOT, a); second = release.build(ROOT, b)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            self.assertEqual(first['sha256'], second['sha256'])
            with zipfile.ZipFile(a) as archive:
                self.assertEqual(archive.namelist(), [p.as_posix() for p in release.files(ROOT)])
                self.assertIsNone(archive.testzip())
                self.assertIn('LICENSE', archive.namelist())
                self.assertIn('model-switcher/SKILL.md', archive.namelist())
                self.assertFalse(any('.checkpoint' in p or '.forge' in p or p.endswith('manual-real-output.json') for p in archive.namelist()))

    @unittest.skipUnless(shutil.which('git'), 'Git is needed to test checkout line endings')
    def test_export_rebuilds_from_a_fresh_checkout_with_autocrlf_enabled(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            exported, checkout = root / 'exported', root / 'checkout'
            original = release.build(ROOT, root / 'original.zip', destination=exported)
            checkout.mkdir()
            env = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}

            def git(*args):
                subprocess.run(['git', *args], cwd=exported, env=env, check=True, capture_output=True)

            git('init', '--quiet', '--template=')
            git('-c', 'core.autocrlf=false', 'add', '--all')
            git('-c', 'core.autocrlf=true', 'checkout-index', '--all', '--prefix=' + checkout.as_posix() + '/')
            rebuilt = release.build(checkout, root / 'rebuilt.zip')
            self.assertEqual(rebuilt['sha256'], original['sha256'])
            self.assertEqual((checkout / '.gitattributes').read_bytes(), (ROOT / '.gitattributes').read_bytes())

    def test_export_refuses_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory).resolve() / 'public'
            release.export(ROOT, dest)
            with self.assertRaisesRegex(ValueError, 'empty'):
                release.export(ROOT, dest)
            self.assertTrue((dest / 'README.md').is_file())


if __name__ == '__main__':
    unittest.main()
