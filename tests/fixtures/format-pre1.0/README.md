# 冻结的旧格式样本（格式承诺）

schema.sql 从 tag `v1.0.0` 的 routes 表去掉 paused / note 两列（即 v1.0.0 之前的格式） 的 app/db.py 建表语句原样抽取，代表该版本存盘的库结构。

规则（照千语集 tests/fixtures/format-1.0 的做法）：**这些文件不许改。**
此后任何版本都必须能打开这份旧库并平滑升级，由 tests/test_format_compat.py 机器校验；
改了样本等于把承诺改没了。新增历史格式请另起 format-x.y 目录，不要动已有的。
