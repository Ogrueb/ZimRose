"""Helpers for tests, in ZimRose and in code that builds on it.

``build_synthetic_zim``, ``build_zimit_zim``, ``build_zimit_wiki_zim`` and ``SynthSpec`` come from
:mod:`zimrose.testing.synthzim`; they are loaded on first use so that
``python -m zimrose.testing.synthzim`` runs cleanly.
"""

__all__ = ["SynthSpec", "build_synthetic_zim", "build_zimit_zim", "build_zimit_wiki_zim"]


def __getattr__(name):
    if name in __all__:
        from zimrose.testing import synthzim

        return getattr(synthzim, name)
    raise AttributeError(name)
