from parselmouth.internals.artifact import get_pypi_names_and_version


def test_linux_dist_info():
    files = ["lib/python3.13/site-packages/numpy-2.0.0.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"numpy": "2.0.0"}


def test_noarch_dist_info():
    files = ["site-packages/foo-1.0.0.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"foo": "1.0.0"}


def test_windows_dist_info():
    files = ["Lib/site-packages/foo-1.0.0.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"foo": "1.0.0"}


def test_windows_lowercase_lib_dist_info():
    files = ["lib/site-packages/idyntree-15.1.0.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"idyntree": "15.1.0"}


def test_windows_py315_lib_python_dist_info():
    """conda-forge's Python 3.15 builds for Windows use lib/python/site-packages/.

    Regression test for https://github.com/prefix-dev/parselmouth/issues/100.
    """
    files = ["lib/python/site-packages/pyyaml-6.0.3.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"pyyaml": "6.0.3"}


def test_windows_py315_capital_lib_python_dist_info():
    """Path from onnxruntime-1.32.0 win-64 py315h13e97e1_200_cuda134."""
    files = ["Lib/python/site-packages/onnxruntime-1.32.0.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"onnxruntime": "1.32.0"}


def test_free_threaded_dist_info():
    """Free-threaded builds (python_abi *_cp314t, *_cp315t) on Linux and macOS
    use lib/pythonX.Yt/site-packages/. Paths from markupsafe-3.0.4 linux-64
    py314h3d6373c_4 and osx-arm64 py315h5d8386d_5.
    """
    files = ["lib/python3.14t/site-packages/markupsafe-3.0.4.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"markupsafe": "3.0.4"}

    files = ["lib/python3.15t/site-packages/markupsafe-3.0.4.dist-info/METADATA"]
    assert get_pypi_names_and_version(files) == {"markupsafe": "3.0.4"}


def test_other_lib_python_dirs_excluded():
    files = [
        "lib/pythonfoo/site-packages/foo-1.0.0.dist-info/METADATA",
        "share/some-tool/bundledpython/lib/python3.14t/site-packages/bar-2.0.0.dist-info/METADATA",
    ]
    assert get_pypi_names_and_version(files) == {}


def test_egg_info_in_site_packages():
    files = ["lib/python3.10/site-packages/foo-1.2.3.egg-info/PKG-INFO"]
    assert get_pypi_names_and_version(files) == {"foo": "1.2.3"}


def test_setuptools_vendor_excluded():
    files = [
        "lib/python3.13/site-packages/setuptools-75.0.0.dist-info/METADATA",
        "lib/python3.13/site-packages/setuptools/_vendor/zipp-3.19.2.dist-info/METADATA",
    ]
    assert get_pypi_names_and_version(files) == {"setuptools": "75.0.0"}


def test_bundled_python_excluded_regression_5917():
    """google-cloud-sdk ships a full bundled CPython under
    share/.../bundledpythonunix/. Its dist-info entries must not be reported
    as PyPI names provided by the conda package.

    Regression test for https://github.com/prefix-dev/pixi/issues/5917.
    """
    files = [
        "share/google-cloud-sdk-565.0.0-0/platform/bundledpythonunix/lib/python3.13/site-packages/grpcio-1.80.0.dist-info/METADATA",
        "share/google-cloud-sdk-565.0.0-0/platform/bundledpythonunix/lib/python3.13/site-packages/cryptography-43.0.1.dist-info/METADATA",
        "share/google-cloud-sdk-565.0.0-0/platform/bundledpythonunix/lib/python3.13/site-packages/cffi-1.17.1.dist-info/METADATA",
    ]
    assert get_pypi_names_and_version(files) == {}


def test_mixed_real_and_bundled():
    files = [
        "lib/python3.12/site-packages/realpkg-1.0.0.dist-info/METADATA",
        "share/some-tool/platform/bundledpythonunix/lib/python3.13/site-packages/grpcio-1.80.0.dist-info/METADATA",
        "opt/some-app/python/site-packages/other-2.0.0.dist-info/METADATA",
    ]
    assert get_pypi_names_and_version(files) == {"realpkg": "1.0.0"}
