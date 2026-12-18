"""Package discovery, which depends on the kind of build (everything else is in pyproject.toml).

An editable install (``pip install -e .``) installs ``examples`` (and ``studies``, the research studies
moved out of it) as a package, so
``from examples.mem_copy ... import ...`` resolves from any working directory.  A
wheel or sdist (``build_backend/waveflow_build.py`` sets ``WAVEFLOW_BUILD_DIST``)
does not: it would put a top-level package named ``examples`` into site-packages.
The examples reach a wheel's users as files in the knowledge bundle,
``waveflow/_kb/``, which ships as package data, not as packages.
"""
import os

from setuptools import find_namespace_packages, setup

include = ["waveflow*"]
if os.environ.get("WAVEFLOW_BUILD_DIST") != "1":
    include += ["examples*", "studies*"]

setup(packages=find_namespace_packages(include=include, exclude=["waveflow._kb*"]))
