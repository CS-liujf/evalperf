# -*- coding: utf-8 -*-
import os
import shutil
import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py
from setuptools.command.sdist import sdist as _sdist

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / 'evalscope' / 'web'
_FRONTEND_BUILT = False


def _should_skip_frontend_build() -> bool:
    raw = os.environ.get('EVALPERF_SKIP_WEB_BUILD') or os.environ.get('EVALSCOPE_SKIP_WEB_BUILD') or ''
    return raw.strip().lower() in {'1', 'true', 'yes'}


def _build_frontend() -> bool:
    """Build evalscope/web/dist via pnpm when building from a source checkout.

    Returns True when a build was executed, False when skipped (e.g. building a
    wheel from an sdist that already bundles evalscope/web/dist without frontend
    sources, or when EVALPERF_SKIP_WEB_BUILD=1 is set).
    """
    global _FRONTEND_BUILT
    if _FRONTEND_BUILT or _should_skip_frontend_build():
        return False

    # Building from an extracted sdist: frontend sources are pruned and dist/ is pre-built.
    if not (WEB_DIR / 'package.json').is_file() or not (WEB_DIR / 'src').is_dir():
        return False

    pnpm = shutil.which('pnpm')
    if not pnpm:
        raise RuntimeError(
            'pnpm is required to build the EvalPerf web frontend during packaging. '
            'Install pnpm (and Node.js) or set EVALPERF_SKIP_WEB_BUILD=1 to skip.'
        )

    if not (WEB_DIR / 'node_modules').is_dir():
        subprocess.run([pnpm, 'install', '--frozen-lockfile'], cwd=WEB_DIR, check=True)

    subprocess.run([pnpm, 'run', 'build'], cwd=WEB_DIR, check=True)
    _FRONTEND_BUILT = True
    return True


class BuildFrontendSdist(_sdist):

    def run(self):
        _build_frontend()
        super().run()


class BuildFrontendPy(_build_py):

    def run(self):
        if not getattr(self, 'editable_mode', False):
            if _build_frontend():
                # Refresh egg_info/manifest and cached data_files so newly hashed
                # assets under evalscope/web/dist/ are discovered during direct
                # wheel builds (e.g. `uv build --wheel` or `uv pip install .`).
                self.reinitialize_command('egg_info')
                self.run_command('egg_info')
                self.__dict__.pop('data_files', None)
            # Clear stale hashed frontend chunks from setuptools' persistent build/lib cache.
            staged_web = Path(self.build_lib) / 'evalscope' / 'web'
            if staged_web.is_dir():
                shutil.rmtree(staged_web)
        super().run()


setup(cmdclass={'sdist': BuildFrontendSdist, 'build_py': BuildFrontendPy})
