#!/usr/bin/env python3
"""Offline regression checks for artifact identity and rootfs admission."""
import ast
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import shlex
import tarfile
import tempfile
import types
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('resolver',ROOT/'scripts/check/resolve-test-artifacts.py')
resolver=importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolver)


class ArtifactIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry=json.loads((ROOT/'baselines/artifact-registry.json').read_text())

    def test_graphics_and_models_resolve_different_rootfs(self):
        graphics=resolver.resolve(self.registry,'1170','G02')
        model=resolver.resolve(self.registry,'1170','C03')
        self.assertEqual(graphics['rootfs']['sha256'],'5d0c2ec8e5c1830f6a93c39d34bd8ae02a99702792e9e16a9d9034388f606d60')
        self.assertNotEqual(graphics['rootfs']['sha256'],model['rootfs']['sha256'])

    def test_trained_rootfs_rejected_for_graphics(self):
        registry=copy.deepcopy(self.registry)
        registry['workload_bindings']['G02'][0]['rootfs_id']='trained-fp32'
        with self.assertRaises(ValueError): resolver.resolve(registry,'1170','G02')

    def test_boot_rootfs_cannot_replace_assets_disk(self):
        registry=copy.deepcopy(self.registry)
        row=next(r for r in registry['workload_bindings']['G02'] if r['stack_id']=='virtio-gpu')
        row['assets_id']='graphics-mesa25'
        with self.assertRaises(ValueError): resolver.resolve(registry,'virtio-gpu','G02')

    def test_venus_host_is_not_inferred_from_same_kernel_release(self):
        native=resolver.resolve(self.registry,'host-native','C03')
        venus=resolver.resolve(self.registry,'virtio-gpu','C03')
        self.assertEqual(native['stack']['host']['release'],venus['stack']['host']['release'])
        self.assertNotEqual(native['stack']['host']['image']['sha256'],venus['stack']['host']['image']['sha256'])
        self.assertIn('/dev/udmabuf',venus['stack']['required_devices'])

    def test_normal_vm_requires_own_host(self):
        normal=resolver.resolve(self.registry,'normal-vm-kvm','C03')
        confidential=resolver.resolve(self.registry,'1170','C03')
        self.assertNotEqual(normal['stack']['host']['image']['sha256'],confidential['stack']['host']['image']['sha256'])
        self.assertFalse(normal['bundle']['workload_hotpath_rmm'])

    def test_system_heavy_model_never_uses_mobile_default_bundle(self):
        heavy=resolver.resolve(self.registry,'system-realm','C03')
        light=resolver.resolve(self.registry,'system-realm','C01')
        self.assertEqual(heavy['bundle']['iterations'],20)
        self.assertEqual(light['bundle']['iterations'],200)
        self.assertIn('/C03/formal',heavy['bundle']['path'])

    def test_gles_compute_does_not_use_minimal_proxy_rootfs(self):
        resolved=resolver.resolve(self.registry,'1170','compute')
        self.assertEqual(resolved['rootfs']['semantic_id'],'graphics-mesa25')

    def test_g01_never_resolves_to_fixed_frame_multiscene_chain(self):
        for stack in ('1170','host-native','virtio-gpu'):
            resolved=resolver.resolve(self.registry,stack,'G01')
            self.assertIn('graphics-accounting',resolved['bundle']['entrypoint']['path'])
            self.assertNotIn('completion-qualification',resolved['bundle']['entrypoint']['path'])

    def test_terrain_launch_is_explicitly_single_scene(self):
        for stack in ('1170','host-native','virtio-gpu'):
            resolved=resolver.resolve(self.registry,stack,'G02')
            args=resolved['binding']['entry_arguments']
            self.assertTrue('G02' in args or 'ncnn-dual-W3-G02-formal' in args)
            self.assertNotIn('G03',args)

    def test_local_mutation_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'input';path.write_bytes(b'accepted')
            record={'path':str(path),'sha256':hashlib.sha256(b'accepted').hexdigest(),'size_bytes':8}
            self.assertFalse(resolver.validate_local(record)[1])
            path.write_bytes(b'changed!')
            self.assertEqual(resolver.validate_local(record)[1][0]['layer'],'local_artifact')

    def test_archive_and_member_hashes_are_both_required(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'runtime.tar.gz'
            with tarfile.open(path,'w:gz') as archive:
                info=tarfile.TarInfo('Image');info.size=7;archive.addfile(info,io.BytesIO(b'payload'))
            record=dict(path=str(path),archive_member='Image',sha256=hashlib.sha256(b'payload').hexdigest(),size_bytes=7,
                        archive_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertFalse(resolver.validate_local(record)[1])
            record['sha256']='0'*64
            self.assertTrue(resolver.validate_local(record)[1])


class OptionalRootfsHash(unittest.TestCase):
    def execute_guard(self,expected,actual):
        source=ast.parse((ROOT/'scripts/run/run-realm-xshm.py').read_text())
        guard=next(node for node in source.body if isinstance(node,ast.If) and isinstance(node.test,ast.Attribute)
                   and node.test.attr=='rootfs_sha256')
        calls=[]
        def remote(command,**kwargs):
            calls.append(command);return types.SimpleNamespace(stdout=actual+'  /root/work load.ext4\n')
        def error(message): raise ValueError(message)
        namespace=dict(a=types.SimpleNamespace(rootfs_sha256=expected,rootfs=PurePosixPath('/root/work load.ext4'),remote_root=PurePosixPath('/root/GPU-SFTP')),
                       remote=remote,shlex=shlex,p=types.SimpleNamespace(error=error),rootfs_verified_sha256=None)
        exec(compile(ast.Module(body=[guard],type_ignores=[]),'rootfs-guard','exec'),namespace)
        return calls,namespace['rootfs_verified_sha256']

    def test_legacy_omission_does_not_add_remote_hashing(self):
        self.assertEqual(self.execute_guard(None,'f'*64),([],None))

    def test_exact_hash_and_shell_quoted_path(self):
        calls,verified=self.execute_guard('A'*64,'a'*64)
        self.assertEqual(verified,'a'*64)
        self.assertEqual(shlex.split(calls[0]),['sha256sum','--','/root/work load.ext4'])

    def test_mismatch_stops_before_runtime_upload(self):
        with self.assertRaisesRegex(ValueError,'rootfs SHA-256 mismatch'):
            self.execute_guard('a'*64,'b'*64)
        text=(ROOT/'scripts/run/run-realm-xshm.py').read_text()
        self.assertLess(text.index('if a.rootfs_sha256:\n'),text.index('for item in inputs:\n'))


if __name__=='__main__':
    unittest.main()
