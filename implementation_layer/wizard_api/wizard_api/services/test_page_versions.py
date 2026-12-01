"""Every test page the wizard has written, by SHA-256 with LF line ends.

Written by scripts/test_page_versions.py; run it after changing a page template.
A package's app.py or ui/index.html passes the package check when it is one of
these (poc_service._test_page_problems). The comment is the first commit and day
of each version.
"""

TEST_PAGE_VERSIONS: dict[str, frozenset[str]] = {
    "app.py": frozenset(
        {
            "aa07504f40c985ffc2ce92a07314e39b8819296cc0f774ec2a027279482acbe5",  # 0cc1fcb1 2026-11-17
            "359e2ff119fbd1f6280abfd6b984776df5f9949ff12541757ba54a8ddbb6fbb7",  # a4a7c6b0 2026-11-17
            "111ac82d3c6b3d04aefa779369aa3c4162ba026c46aa0b1866ab915deedf31f2",  # 458bcf16 2026-11-17
            "25c3e6d853c0ef9467c290cca6edc36f2b9d33a4122d635059698eca3e2eb8ea",  # c004cf16 2026-11-17
            "0c3ae5cf73e4a5ec146b22355d498914fc1f1c7a30d4e9a83352072ef76b4349",  # 315b656a 2026-11-17
            "fc5be8ccfefef8155aaae4219308187656e5a5966e04fec6c7833aafef1da393",  # a870dce9 2026-11-17
            "f1e7df2b3d51d76d1bb6adc372c8b3f0f8eac2e10b36ffcc7ca9dedb578e69f1",  # 2a64e9c0 2026-11-17
            "d74f60e39bd0f71c6599d12a8e88474aaedf29cc6b72ed5ff474941c89a9e757",  # 0ac56c40 2026-11-17
            "cc572cd5c0c019aca1c2795e1ddb5b313f31696cc6ee3be07a115623e7ccc0bf",  # b4453dcc 2026-11-17
            "3f8381edc9d32e15fa22509600da3052f884acb25df4ffc4e2388c01500dbaca",  # dfccdec4 2026-11-18
            "33102ed569263d859556754c16a3658033388b616a4e68f2c683b296bf062d17",  # 8c497d16 2026-11-18
            "76421594a54b11ced3bd2ac5df6e04b9d7508c6d5f96cd4bb8f8c6706be5927b",  # 15e3417d 2026-11-18
            "f5ead9237e73a9a1e6bb8314e4994d89c92666b085112546822f0a18e51fafcf",  # 1a62e8ac 2026-11-18
            "1e6bf4a0ba13b3ab326e2ef86f9c501e4c819839a66255468c2183cd69646f7b",  # 0c4c681e 2026-11-18
            "5d11956a92ad41b5d9eaa70cf16fe4d4d300895e5e9d076ea3936d161eb29a8a",  # 9a49886d 2026-11-18
            "6ca2150a8856bcfd8d5e9fa7f86015ad3cc989747b71a69a8f6eb8a0d0398042",  # c17c1d21 2026-11-29
            "9444f6b8143ef0a6f541413cee09806dbb5444bf2cc4df576c8cdc79e10f4a7e",  # e061f2c1 2026-11-30
            "b9997992902f17bc75c7a86078dad44415cc72952ae60866419aae7585e74ee7",  # 75d2b586 2026-11-30
            "73de9ad93e08a0db8fbecf5d0cd58f3cd741c91eacb06b22d41b12393ac8eb3c",  # cf29ba15 2026-11-30
        }
    ),
    "ui/index.html": frozenset(
        {
            "ff2a3d52e555480577738c4c14b12e9f30d52cbd4cba28706c59dd1e4b7d90da",  # 0cc1fcb1 2026-11-17
            "4784b7710d5a0c47ad19c864c981fc075ec0969cbb5410e912a7bb8de6cfa2c5",  # 74bdfe4b 2026-11-17
            "694a29cf69061aedf7b65f6a9822665a940f2ba85c8b4616668c3f809914925a",  # 458bcf16 2026-11-17
            "48189dd41878c5eb2ba08732b2f3530c25a7f5feb59d16c9f2b225e54c9e988b",  # dae55292 2026-11-17
            "585a3c7816e68bc1d7aece05d2957ac7c3035e216d58093cec63c5440f362028",  # 2a64e9c0 2026-11-17
            "a1cbb8a4db24875f1a1506dedd698528829ab6b9f920c49ee792a09218a31164",  # eaebb4b7 2026-11-29
            "b150b1319f6c3e14f8c5e7d8c15c7ffc10a5f0d78ac805e6fecab63f134e9d61",  # 315f9399 2026-11-29
            "16750dc30491a929b7b9980e4b5a0ee379c503da3f9d757199b1e41ca52664d3",  # e061f2c1 2026-11-30
            "8bcf73a269074be35d47129204c0a09d82413120563cde7b157d7413b578c133",  # 75d2b586 2026-11-30
            "9aaebe65f313709fc6a23f14dc57403e1da3ab4536cf7012aff4e59e9429bf32",  # b10a7208 2026-12-01
        }
    ),
}
