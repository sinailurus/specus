#!/usr/bin/env python3
"""从 CHANGELOG.md 摘取指定版本的段落，生成 GitHub Release 正文。

用法：
  python scripts/release_notes.py 1.2.5 [--changelog CHANGELOG.md]
      [--prepend packaging/release-notes-header.md] [--output release_notes.md]

规则：
  - 兼容两种版本标题：## [1.2.5] - 2026-12-01 与 ## 1.1.4 - 2026-12-02
  - 段落 = 该标题之后到下一个 "## " 标题之前的全部内容
  - 找不到段落或段落为空时以非零状态退出，阻止发出空说明的 Release
"""
import argparse
import re
import sys
from pathlib import Path

HEADING = re.compile(r"^##\s+\[?(?P<ver>[^\]\s]+)\]?(?:\s+-\s+[^\n]*)?\s*$")


def extract(text: str, version: str) -> str:
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        m = HEADING.match(line)
        if m and m.group("ver") == version:
            start = i + 1
            break
    if start is None:
        raise SystemExit(f"CHANGELOG 里没有版本 {version} 的段落，请先补 CHANGELOG 再发版")
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    body = "\n".join(lines[start:end]).strip()
    if not body:
        raise SystemExit(f"CHANGELOG 里版本 {version} 的段落为空")
    return body


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version", help="版本号，如 1.2.5 或 1.7.1-beta.2")
    ap.add_argument("--changelog", default="CHANGELOG.md")
    ap.add_argument("--prepend", help="放在正文最前面的说明文件（部署指引等）")
    ap.add_argument("--output", help="写入文件；缺省打印到标准输出")
    args = ap.parse_args()

    version = args.version.lstrip("v")
    body = extract(Path(args.changelog).read_text(encoding="utf-8"), version)
    parts = []
    if args.prepend:
        head = Path(args.prepend).read_text(encoding="utf-8").strip()
        if head:
            parts.append(head)
    parts.append(f"## 更新内容（v{version}）")
    parts.append(body)
    out = "\n\n".join(parts) + "\n"
    if args.output:
        Path(args.output).write_text(out, encoding="utf-8")
        print(f"release notes -> {args.output} ({len(out)} chars)")
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
