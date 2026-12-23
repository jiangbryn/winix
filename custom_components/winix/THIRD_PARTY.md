# Third-party notices

This fork builds on [iprak/winix v2.0.5](https://github.com/iprak/winix/tree/v2.0.5), distributed under the [MIT license](LICENSE-upstream.txt).

## pycognito

The password challenge code in `_cognito.py` is adapted from [pycognito 2024.5.1](https://github.com/NabuCasa/pycognito/blob/4f6c90a455c2d63b3014492e1c08ad1b82c886e3/pycognito/aws_srp.py) under the [Apache License 2.0](LICENSE-pycognito.txt). Credit belongs to the pycognito authors and contributors.

The original `pycognito/aws_srp.py` matched the source in the [PyPI wheel](https://pypi.org/project/pycognito/2024.5.1/#files) byte for byte. The original file's SHA-256 was `dac645778d0f40af701fe7712765d53a1ed787f1f58b4c0740bf19d93a4e4de0`.

This copy omits SDK client setup, network operations, device registration and other challenge flows. It uses a timezone-aware UTC clock and local formatting changes. The HA integration handles transport. Review new upstream versions before replacing this subset.

## Winix controller

The compatibility identifier in `helpers.py` follows the mobile identifier convention in [hfern/winix v0.3.0](https://github.com/hfern/winix/tree/aa3add00821d965b35cd7c6b9bf3e8e2034083ad) under the [MIT license](LICENSE-winixctl.txt). This fork does not install its Python package or command-line tools.
