import argparse
import errno
import hashlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

spec = importlib.util.spec_from_file_location('pinned_engine', Path(__file__).resolve().parents[1] / 'codex_cli_image_gen.py')
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


class OpenClawTests(unittest.TestCase):
    def invoke(self, mode='ok', reference=False, metadata_error=None, partial=False, no_meta=False, fit=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            output = root / 'output.jpg'
            output.write_bytes(b'stale')
            ref = root / 'ref.png'
            Image.new('RGB', (32, 32), 'blue').save(ref)
            original_reference = ref.read_bytes()
            meta_path = engine.default_meta_path(output)
            args = argparse.Namespace(filename=str(output), no_meta=no_meta, meta_json=None,
                reference_receipt=root / 'receipt.json' if reference else None, reference_image=ref if reference else None,
                image_model='openai/gpt-image-2.6-sunburst', quality='medium', size='1024x1024',
                timeout_ms=9000, prompt='exact prompt', postprocess_transparent='off',
                max_width=None, max_size=40, jpeg_quality=90, flatten_to_jpeg=True)
            if mode == 'invalid-model':
                args.image_model = 'google/gemini'
            raw_size = (80, 60)
            if fit:
                args.fit_size = '1024x1024' if reference else '1280x720'
                args.size = '1024x1024' if reference else '2048x1152'
                args.max_size = 1280
                raw_size = (1254, 1254) if reference else (1672, 941)
            if mode == 'ratio':
                raw_size = (1536, 1024)
            if mode == 'small':
                raw_size = (1279, 720)
            if mode == 'short':
                raw_size = (1280, 719)
            if mode == 'bad-fit':
                args.fit_size = '01280x720'
            if mode == 'bad-preset':
                args.size = '9999x1152'
            if mode == 'larger-than-request':
                args.size = '1024x1024'
            if mode == 'max-width':
                args.max_width = 1279
            if mode == 'max-size':
                args.max_size = 1279
            raw_bytes = None

            def fake(cmd, **kwargs):
                nonlocal raw_bytes
                self.assertEqual(['openclaw', 'infer', 'image', 'edit' if reference else 'generate'], cmd[:4])
                for key, value in [('--agent', 'main'), ('--model', args.image_model), ('--quality', 'medium'),
                                   ('--timeout-ms', '9000'), ('--prompt', 'exact prompt'), ('--output-format', 'png'),
                                   ('--size', args.size)]:
                    self.assertEqual(value, cmd[cmd.index(key) + 1])
                self.assertTrue(kwargs['capture_output'])
                if reference:
                    snapshot = Path(cmd[cmd.index('--file') + 1])
                    self.assertNotEqual(ref, snapshot)
                    self.assertEqual(ref.read_bytes(), snapshot.read_bytes())
                raw = Path(cmd[cmd.index('--output') + 1])
                self.assertEqual(raw.resolve(), raw)
                self.assertFalse(raw.exists())
                if mode != 'missing':
                    Image.new('RGB', raw_size, 'red').save(raw)
                    if mode == 'invalid-image':
                        raw.write_bytes(b'not an image')
                    raw_bytes = raw.read_bytes()
                data = dict(ok=True, provider='openai', model='gpt-image-2.6-sunburst', attempts=[],
                            ignoredOverrides=[], capability='image.edit' if reference else 'image.generate',
                            transport='local', outputs=[dict(path=str(raw), size=raw.stat().st_size if raw.exists() else 10)])
                if mode == 'model': data['model'] = 'gpt-image-2'
                if mode == 'provider': data['provider'] = 'google'
                if mode == 'fallback': data['attempts'] = [{'provider': 'openai', 'model': args.image_model}]
                if mode == 'ignored': data['ignoredOverrides'] = [{'key': 'quality', 'value': 'medium'}]
                if mode == 'stale': data['outputs'][0]['path'] = str(output)
                size_override = {'key': 'size', 'value': args.size}
                if mode == 'ignored-size' or (fit and mode == 'ok' and not reference):
                    data['ignoredOverrides'] = [size_override]
                if mode == 'extra-override':
                    data['ignoredOverrides'] = [size_override, {'key': 'quality', 'value': 'medium'}]
                if mode == 'duplicate-override':
                    data['ignoredOverrides'] = [size_override, size_override]
                if mode == 'malformed-override':
                    data['ignoredOverrides'] = [dict(size_override, extra=True)]
                if mode == 'override-type':
                    data['ignoredOverrides'] = size_override
                if mode == 'wrong-override':
                    data['ignoredOverrides'] = [dict(size_override, value='1280x720')]
                if mode == 'wrong-capability': data['capability'] = 'image.edit'
                if mode == 'wrong-transport': data['transport'] = 'gateway'
                if mode == 'not-ok': data['ok'] = 1
                if mode == 'wrong-bytes': data['outputs'][0]['size'] += 1
                if mode == 'duplicate-output': data['outputs'].append(data['outputs'][0])
                if fit:
                    data['outputs'][0].update(width=raw_size[0], height=raw_size[1])
                if mode == 'wrong-width': data['outputs'][0]['width'] += 1
                if mode == 'width-type': data['outputs'][0]['width'] = str(raw_size[0])
                if mode == 'wrong-height': data['height'] = raw_size[1] + 1
                stdout = json.dumps(data)
                if mode == 'duplicate-field':
                    stdout = '{"ignoredOverrides":[{"key":"quality","value":"medium"}],' + stdout[1:]
                return subprocess.CompletedProcess(cmd, 7 if mode == 'failed' else 0,
                    'bad json' if mode == 'json' else stdout, '')
            write_text = Path.write_text
            metadata_writes = []
            def persist(path, text, *positional, **kwargs):
                if path == meta_path:
                    metadata_writes.append(json.loads(text))
                    if metadata_error:
                        if mode == 'ok':
                            self.assertTrue(output.exists())
                            self.assertEqual('delivered', json.loads(args.reference_receipt.read_text())['status'])
                        if partial:
                            write_text(path, text[:40])
                        raise metadata_error
                return write_text(path, text, *positional, **kwargs)
            stdout, stderr = io.StringIO(), io.StringIO()
            def save_final(raw, output):
                if mode == 'wrong-final-dimensions':
                    Image.new('RGB', (1280, 721)).save(output)
                elif mode == 'corrupt-final':
                    output.write_bytes(b'invalid')
                else:
                    return copyfile(raw, output)

            copyfile = engine.shutil.copyfile
            with patch.object(engine.subprocess, 'run', side_effect=fake) as run, \
                 patch.object(engine, 'ensure_auth', side_effect=AssertionError('must not read auth')), \
                 patch.object(engine.shutil, 'copyfile', side_effect=save_final), \
                 patch.object(Path, 'write_text', new=persist), patch.object(engine.sys, 'stdout', stdout), patch.object(engine.sys, 'stderr', stderr):
                code = engine.run_openclaw(args)
            if mode in ('bad-fit', 'bad-preset', 'larger-than-request', 'max-width', 'max-size', 'invalid-model'):
                run.assert_not_called()
            self.assertEqual(original_reference, ref.read_bytes())
            if metadata_error:
                self.assertNotEqual(0, code)
                self.assertEqual('', stdout.getvalue())
                self.assertEqual(1, len(metadata_writes))
                self.assertEqual('success' if mode == 'ok' else 'failed', metadata_writes[0]['status'])
                self.assertFalse(output.exists())
                self.assertFalse(args.reference_receipt.exists())
                self.assertFalse(meta_path.exists())
                self.assertIn(str(metadata_error) if mode == 'ok' else 'OpenClaw image request failed (exit 7)', stderr.getvalue())
                return
            if no_meta:
                self.assertFalse(meta_path.exists())
                self.assertEqual([], metadata_writes)
            else:
                meta = json.loads(meta_path.read_text())
            if mode != 'ok':
                self.assertNotEqual(0, code)
                self.assertFalse(output.exists())
                self.assertFalse(args.reference_receipt and args.reference_receipt.exists())
                self.assertEqual('failed', meta['status'])
                self.assertNotIn('output', meta)
                self.assertNotIn('geometry', meta['generation'])
                return
            self.assertEqual(0, code)
            if not no_meta:
                self.assertEqual('success', meta['status'])
                self.assertEqual(args.image_model, meta['generation']['requested']['model'])
                self.assertEqual(args.size, meta['generation']['requested']['size'])
                self.assertEqual('gpt-image-2.6-sunburst', meta['generation']['result']['model'])
                if fit:
                    self.assertEqual({'fitSize': args.fit_size, 'rawSize': f'{raw_size[0]}x{raw_size[1]}',
                                      'outputSize': args.fit_size}, meta['generation']['geometry'])
                    self.assertEqual([] if reference else [{'key': 'size', 'value': args.size}],
                                     meta['generation']['result']['ignoredOverrides'])
                    self.assertEqual(hashlib.sha256(raw_bytes).hexdigest(), meta['output']['rawSha256'])
                    self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), meta['output']['sha256'])
                else:
                    self.assertNotIn('geometry', meta['generation'])
            with Image.open(output) as image:
                expected_size = tuple(map(int, args.fit_size.split('x'))) if fit else (40, 30)
                self.assertEqual(('JPEG', expected_size), (image.format, image.size))
            if reference:
                receipt = json.loads(args.reference_receipt.read_text())
                self.assertEqual(3, receipt['schemaVersion'])
                self.assertEqual(hashlib.sha256(ref.read_bytes()).hexdigest(), receipt['referenceSha256'])
                self.assertEqual(len(original_reference), receipt['referenceBytes'])
                self.assertEqual(str(ref), receipt['referencePath'])
                self.assertEqual(hashlib.sha256(output.read_bytes()).hexdigest(), receipt['outputSha256'])

    def test_generate_and_reference_edit(self):
        self.invoke()
        self.invoke(reference=True)

    def test_metadata_delivery_failure_cleans_reference_edit(self):
        for error, partial in [(PermissionError(errno.EACCES, 'metadata denied'), False),
                               (OSError(errno.ENOSPC, 'metadata disk full'), False),
                               (OSError(errno.ENOSPC, 'metadata disk full'), True)]:
            with self.subTest(error=error, partial=partial):
                self.invoke(reference=True, metadata_error=error, partial=partial)

    def test_failure_metadata_error_preserves_original_cause(self):
        for error in (PermissionError(errno.EACCES, 'metadata denied'),
                      OSError(errno.ENOSPC, 'metadata disk full')):
            with self.subTest(error=error):
                self.invoke('failed', reference=True, metadata_error=error, partial=True)

    def test_reference_edit_without_metadata(self):
        self.invoke(reference=True, no_meta=True)

    def test_fail_closed(self):
        for mode in ['model', 'provider', 'fallback', 'ignored', 'ignored-size', 'stale', 'failed', 'missing', 'json', 'invalid-model']:
            with self.subTest(mode=mode):
                self.invoke(mode, reference=True)

    def test_fit_body_and_reference_edit(self):
        self.invoke(fit=True)
        self.invoke(fit=True, reference=True)

    def test_fit_rejects_unverified_results(self):
        for mode in ('model', 'provider', 'fallback', 'wrong-capability', 'wrong-transport', 'not-ok',
                     'ignored', 'extra-override', 'duplicate-override', 'malformed-override', 'override-type',
                     'wrong-override', 'duplicate-field', 'ratio', 'small', 'short', 'wrong-width', 'width-type',
                     'wrong-height', 'stale', 'missing', 'wrong-bytes', 'duplicate-output', 'invalid-image',
                     'wrong-final-dimensions', 'corrupt-final'):
            with self.subTest(mode=mode):
                self.invoke(mode, fit=True)

    def test_fit_preflight_rejects_bounds(self):
        for mode in ('bad-fit', 'bad-preset', 'larger-than-request', 'max-width', 'max-size', 'invalid-model'):
            with self.subTest(mode=mode):
                self.invoke(mode, fit=True)

    def test_fit_options_reject_legacy_and_duplicates(self):
        common = [str(Path(engine.__file__)), '--fit-size=1280x720', '-p', 'p', '-f', '/unused']
        for extra in ([], ['--backend', 'openclaw-infer', '--fit-size', '1280x720'],
                      ['--backend=openclaw-infer', '--size=2048x1152', '--size', '2048x1152'],
                      ['--backend=openclaw-infer', '--quality=high', '--quality=medium'],
                      ['--backend=openclaw-infer', '--flatten-to-jpeg', '--flatten-to-jpeg']):
            with self.subTest(extra=extra), patch.object(engine.sys, 'argv', common + extra), \
                 patch.object(engine, 'ensure_auth') as auth, patch.object(engine, 'run_openclaw') as run:
                self.assertEqual(1, engine.main())
                auth.assert_not_called()
                run.assert_not_called()

        legacy = [str(Path(engine.__file__)), '--backend=openclaw-infer', '-p', 'p', '-f', '/unused',
                  '--size=1536x1024', '--size=1024x1024']
        with patch.object(engine.sys, 'argv', legacy), patch.object(engine, 'run_openclaw', return_value=0) as run:
            self.assertEqual(0, engine.main())
            self.assertIsNone(run.call_args.args[0].fit_size)
            self.assertEqual('1024x1024', run.call_args.args[0].size)

    def test_reference_alias_rejected_before_any_writes(self):
        for destination in ('filename', 'meta_json', 'reference_receipt'):
            for alias in ('same', 'symlink', 'hardlink'):
                with self.subTest(destination=destination, alias=alias), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory).resolve()
                    reference = root / 'reference.png'
                    Image.new('RGB', (32, 32), 'blue').save(reference)
                    original = reference.read_bytes()
                    paths = dict(filename=root / 'output.png', meta_json=root / 'meta.json',
                                 reference_receipt=root / 'receipt.json')
                    for path in paths.values():
                        path.write_bytes(b'existing destination')
                    target = root / 'alias.png'
                    if alias == 'symlink':
                        target.symlink_to(reference)
                    elif alias == 'hardlink':
                        target.hardlink_to(reference)
                    else:
                        target = reference
                    paths[destination] = target
                    before = {path: path.read_bytes() for path in paths.values()}
                    args = argparse.Namespace(**paths, no_meta=False, reference_image=reference)
                    with patch.object(engine.subprocess, 'run') as run:
                        self.assertNotEqual(0, engine.run_openclaw(args))
                    run.assert_not_called()
                    self.assertEqual(original, reference.read_bytes())
                    for path, data in before.items():
                        self.assertEqual(data, path.read_bytes())

    def test_destination_overlap_rejected_before_cleanup(self):
        for first, second in (('filename', 'meta_json'), ('filename', 'reference_receipt'),
                              ('meta_json', 'reference_receipt')):
            with self.subTest(first=first, second=second), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                paths = dict(filename=root / 'output.png', meta_json=root / 'meta.json',
                             reference_receipt=root / 'receipt.json')
                for path in paths.values():
                    path.write_bytes(b'preserve')
                paths[second] = paths[first]
                args = argparse.Namespace(**paths, no_meta=False, reference_image=None)
                with patch.object(engine.subprocess, 'run') as run:
                    self.assertNotEqual(0, engine.run_openclaw(args))
                run.assert_not_called()
                for path in paths.values():
                    self.assertEqual(b'preserve', path.read_bytes())

    def test_symlink_temporary_root_succeeds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            real = root / 'real'
            real.mkdir()
            alias = root / 'alias'
            alias.symlink_to(real, target_is_directory=True)
            with patch.object(tempfile, 'tempdir', str(alias)):
                self.invoke()
                self.invoke(reference=True)

    def test_metadata_failures_with_symlink_temporary_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            real = root / 'real'
            real.mkdir()
            alias = root / 'alias'
            alias.symlink_to(real, target_is_directory=True)
            with patch.object(tempfile, 'tempdir', str(alias)):
                self.test_metadata_delivery_failure_cleans_reference_edit()
                self.test_failure_metadata_error_preserves_original_cause()

    def test_initial_cleanup_failure_cleans_remaining_artifacts(self):
        for operation in ('mkdir', 'output', 'metadata', 'receipt'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                output, meta, receipt, reference = (root / name for name in
                    ('output.png', 'meta.json', 'receipt.json', 'reference.png'))
                output.write_bytes(b'stale output')
                meta.write_text(json.dumps({'status': 'success'}))
                receipt.write_text(json.dumps({'status': 'delivered'}))
                reference.write_bytes(b'preserve reference')
                args = argparse.Namespace(filename=str(output), no_meta=False, meta_json=str(meta),
                    reference_receipt=receipt, reference_image=reference,
                    image_model='openai/gpt-image-2.6-sunburst', prompt='prompt',
                    quality='medium', size='1024x1024', timeout_ms=9000)
                denied = {'output': output, 'metadata': meta, 'receipt': receipt}.get(operation)
                failure = PermissionError(errno.EACCES, 'initial ' + operation + ' denied')
                unlink, mkdir, write_text = Path.unlink, Path.mkdir, Path.write_text
                attempted = []

                def remove(path, *positional, **kwargs):
                    attempted.append(path)
                    if path == denied:
                        raise failure
                    return unlink(path, *positional, **kwargs)

                def make_directory(path, *positional, **kwargs):
                    if operation == 'mkdir' and path == output.parent:
                        raise failure
                    return mkdir(path, *positional, **kwargs)

                def persist(path, text, *positional, **kwargs):
                    if operation == 'metadata' and path == meta:
                        raise PermissionError(errno.EACCES, 'failure metadata denied')
                    return write_text(path, text, *positional, **kwargs)

                stdout, stderr = io.StringIO(), io.StringIO()
                with patch.object(Path, 'unlink', new=remove), patch.object(Path, 'mkdir', new=make_directory), \
                     patch.object(Path, 'write_text', new=persist), patch.object(engine.subprocess, 'run') as run, \
                     patch.object(engine.sys, 'stdout', stdout), patch.object(engine.sys, 'stderr', stderr):
                    self.assertEqual(1, engine.run_openclaw(args))
                run.assert_not_called()
                self.assertEqual('', stdout.getvalue())
                self.assertIn(str(failure), stderr.getvalue())
                self.assertEqual(b'preserve reference', reference.read_bytes())
                for path in (output, meta, receipt):
                    self.assertIn(path, attempted)
                    if path == denied:
                        self.assertIn('Could not remove ' + str(path), stderr.getvalue())
                    elif path != meta:
                        self.assertFalse(path.exists())
                if operation in ('output', 'receipt'):
                    evidence = json.loads(meta.read_text())
                    self.assertEqual('failed', evidence['status'])
                    self.assertEqual(str(failure), evidence['error'])
                elif operation == 'metadata':
                    self.assertEqual('success', json.loads(meta.read_text())['status'])
                else:
                    self.assertFalse(meta.exists())

    def test_unknown_backend_and_legacy_default(self):
        script = str(Path(engine.__file__))
        result = subprocess.run(['python3', script, '--backend', 'unknown', '-p', 'p', '-f', '/tmp/unused'], capture_output=True)
        self.assertNotEqual(0, result.returncode)
        with patch.object(engine.sys, 'argv', [script, '-p', 'p', '-f', '/tmp/unused']), patch.object(engine, 'ensure_auth', return_value=(False, 'legacy auth called')) as auth:
            self.assertEqual(1, engine.main())
            auth.assert_called_once()


if __name__ == '__main__':
    unittest.main()
