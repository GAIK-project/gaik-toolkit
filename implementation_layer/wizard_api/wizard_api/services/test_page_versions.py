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
        # this branch
        (
            "8cbf7cadc6452d8b7d9fbf7a53772fa6423f27aa3f1f8870f29f729710b9ce6b",
            "5219a4006d881dcd554efdf476f25c5c2965f92f0f32b9b5f1a04490f8519301",
        ),
    }
)
