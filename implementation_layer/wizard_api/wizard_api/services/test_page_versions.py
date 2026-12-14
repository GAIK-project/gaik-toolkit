"""The test pages the wizard has released, by SHA-256 with LF line ends.

Written by scripts/test_page_versions.py; run it after changing a page template.
A package's app.py and ui/index.html pass the package check when together they
are one of these (poc_service._test_page_problems). The comment is the first
release that carried each page, or "this branch" for a page not released yet.
"""

TEST_PAGE_FILES: tuple[str, ...] = (
    "app.py",
    "ui/index.html",
)

TEST_PAGE_VERSIONS: frozenset[tuple[str, ...]] = frozenset(
    {
        # wizard-v2-0.5.0
        (
            "5d11956a92ad41b5d9eaa70cf16fe4d4d300895e5e9d076ea3936d161eb29a8a",
            "585a3c7816e68bc1d7aece05d2957ac7c3035e216d58093cec63c5440f362028",
        ),
        # wizard-v2-0.9.0
        (
            "73de9ad93e08a0db8fbecf5d0cd58f3cd741c91eacb06b22d41b12393ac8eb3c",
            "8bcf73a269074be35d47129204c0a09d82413120563cde7b157d7413b578c133",
        ),
        # wizard-v2-0.9.2
        (
            "7fec9dd79416ecfbc8943a4e02cc727faf2a7eba7817f224f6341e5d493feb67",
            "3f26950a59008b000c6bcf1cd2fa8a0e4ea6a82e90ce12308e4e40875eb45d49",
        ),
        # wizard-v2-0.11.0
        (
            "ae7dd2f19a360c3b158411f0b25e5fd9af8641af7f07e57fbafc4acaa0e7a824",
            "1efe05bb98ae4422dfde731f0bb0150444396a7930461f152592aa7d85b96743",
        ),
        # this branch
        (
            "dc8e7cdbcfe794cbe2091bbdb49c14fd8891aa8adaa05240791975201947589f",
            "1efe05bb98ae4422dfde731f0bb0150444396a7930461f152592aa7d85b96743",
        ),
    }
)
