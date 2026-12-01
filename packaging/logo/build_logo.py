# -*- coding: utf-8 -*-
"""Specus logo 生成器（定稿 2026-12-01，连拱桥方向 · Cloudflare 主题橙）。
设计：CF logo 同款橙渐变底 rx228（#FBAD41→#F6821F）；白色古罗马引水桥——
外挑檐口顶梁 + 缝 + 双大拱桥身（拱洞透渐变底，Pont du Gard 韵律）；
顶梁左上一层错位淡影（SubDeck 层叠语系的克制表达）；桥顶上方一道细掠空弧
收一枚光点（水从上游引来的动势，笔画语法与 SubDeck 对勾同源：一笔、圆头）。
TA 拍板 v2 B 连拱桥（2026-12-01），色系按指示采用 Cloudflare 主题色。
导出：SVG 源文件 / PNG 全尺寸 / maskable 512 / 网页图标（ico/icns 随桌面包区再出）。
"""
import os
import cairosvg

OUT = "/home/z/my-project/specus/packaging/logo"
os.makedirs(OUT, exist_ok=True)

ORA = "#FBAD41"            # CF 渐变亮端（黄橙）
ORA_D = "#F6821F"          # CF 渐变深端（主橙）

BG = f'''<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="{ORA}"/><stop offset="1" stop-color="{ORA_D}"/>
</linearGradient></defs>'''

BODY = '''<path fill-rule="evenodd" d="M272 700 V404 H752 V700 Z M322 700 V620 A70 70 0 0 1 462 620 V700 Z M562 700 V620 A70 70 0 0 1 702 620 V700 Z" fill="#ffffff"/>'''
LINTEL = '''<rect x="248" y="320" width="528" height="72" rx="20" fill="#ffffff"/>'''
SHADOW = '''<g transform="rotate(-3 512 512) translate(-16 -10)" opacity="0.35"><rect x="248" y="320" width="528" height="72" rx="20" fill="#ffffff"/></g>'''
ARC = '''<path d="M340 252 Q 515 168 682 242" fill="none" stroke="#ffffff" stroke-width="28" stroke-linecap="round"/>
<circle cx="682" cy="242" r="26" fill="#ffffff"/>'''

SVG_FULL = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
{BG}
<rect width="1024" height="1024" rx="228" fill="url(#bg)"/>
{SHADOW}
{LINTEL}
{BODY}
{ARC}
</svg>'''

# ---------- favicon 简化版（<=48px：单大拱桥 + 粗弧，去梁影） ----------
BODY_S = '''<path fill-rule="evenodd" d="M300 660 V392 H724 V660 Z M438 660 V520 A74 74 0 0 1 586 520 V660 Z" fill="#ffffff"/>'''
LINTEL_S = '''<rect x="276" y="308" width="472" height="76" rx="20" fill="#ffffff"/>'''
ARC_S = '''<path d="M340 232 Q 512 152 684 232" fill="none" stroke="#ffffff" stroke-width="48" stroke-linecap="round"/>
<circle cx="684" cy="232" r="44" fill="#ffffff"/>'''

SVG_SIMPLE = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
{BG}
<rect width="1024" height="1024" rx="228" fill="url(#bg)"/>
{LINTEL_S}
{BODY_S}
{ARC_S}
</svg>'''

# ---------- maskable（图形收缩进安全区，全幅纯主色底） ----------
SVG_MASKABLE = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
<rect width="1024" height="1024" fill="{ORA_D}"/>
<g transform="translate(512 512) scale(0.72) translate(-512 -512)">
{BG}
{SHADOW}
{LINTEL}
{BODY}
{ARC}
</g>
</svg>'''


def render(svg: str, path: str, size: int) -> None:
    cairosvg.svg2png(bytestring=svg.encode(), write_to=path, output_width=size, output_height=size)


for size, svg in [(1024, SVG_FULL), (512, SVG_FULL), (192, SVG_FULL), (180, SVG_FULL), (64, SVG_FULL)]:
    render(svg, f"{OUT}/logo-{size}.png", size)
for size, svg in [(48, SVG_SIMPLE), (32, SVG_SIMPLE), (16, SVG_SIMPLE)]:
    render(svg, f"{OUT}/logo-{size}.png", size)
render(SVG_MASKABLE, f"{OUT}/logo-maskable-512.png", 512)

for name, svg in [("logo.svg", SVG_FULL), ("logo-simple.svg", SVG_SIMPLE),
                  ("logo-maskable.svg", SVG_MASKABLE)]:
    with open(f"{OUT}/{name}", "w", encoding="utf-8") as f:
        f.write(svg)

print("done:", sorted(f for f in os.listdir(OUT) if not f.startswith("_")))
