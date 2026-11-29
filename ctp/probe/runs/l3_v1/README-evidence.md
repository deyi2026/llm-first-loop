# L3 v1 真实照片原生窗口重判读——证据记录（2026-11-30 收口）

任务：TASK-d5c4b041-002（GOAL-20261128-d5c4b041）。v1 reader（1025a87ad，含 rectify 矫正支路）对 24 张真实照片原生窗口逐码重判读，与 v0 全拒基线对照。

## 结论摘要
- **v0 基线（全拒）**：`runs/l3/probe-results.json` 放大窗口 24/24 拒（reader 真实拒读 `no_tag_found`×37）；`runs/l3_native/probe-results.json` 原生窗口 24/24 拒（`attempts=[]`——窗口 <MIN_WINDOW=900 机械门槛，未触达 reader）。
- **v1 Run A（放大窗口，v0 同口径）**：decoded 4/24（4/4 位置 match），resolved 1，unresolved 3，rejected 20 → PROBE PASS。
- **v1 Run B（原生分辨率，`--min-window 300` 放宽探针取景地板）**：decoded 9/24（9/9 位置 match），resolved 1，unresolved 8，rejected 15 → PROBE PASS。
- **布局一致性 / 假 ID**：两 run `layout-consistency.json` 判定 `fake_id_count=0`、无 anomaly。判据：`expected_index=(行−1)×6+(列−1)`（4×(2×3) 拼版位、码 0..23 行主序——由 13/13 解码 index 严格满足该算术确立；备择假设"同板复制+slot 偏移"与观测算术不符，已拒）。唯一 resolved（r2c3→index 8→`ORG-CTPP:00000003`）与 `registry/index_to_target_id.json` 精确吻合；其余 unresolved 均为真未注册索引（2/10/11/14/15/17/20/23），unresolved 语义=真实未命中非降级。

## 身份与参数声明（如实）
- reader 代码：`origin/main=1025a87ad` 的 `ctp/src`（v1：rectify.py 新增 + decode36h11/pose/reader 修订），`git archive` 抽取至 `.tmp-l3v1/ctp_src_v1` 执行；主检出区（topology checkout）未触碰。
- 探针脚本：`.tmp-l3v1/b8_probe_v1.py` = `ctp/probe/b8_probe.py` 逐字复制 + 最小补丁（v1 代码路径、`sigma_px_rectified=0.6`、reader 身份、`--min-window` 参数化）；窗口收缩/判定逻辑/记录 schema 与原版一致。
- 入库存证副本：本仓 `ctp/probe/b8_probe_v1.py`、`ctp/probe/layout_check2.py` 为上述已执行原件的脱敏副本（`<WORKSPACE>`=执行宿主检出根，机械替换）；原件 SHA-256：b8_probe_v1.py=`bf77f09d5e1e5f09bc3cbc2022c2d7b8c2c61e00020cf3d169df4630d01df664`、layout_check2.py=`94ee85e1978bd647ca15c69ad3ac0260c2facfaeec00a282d8c4c23d163bd85f`。
- `reader_id=reader-v1-probe`，`reader_version=1.0.0`；`σ_px=0.3`（沿 v0 探针惯例）；**`σ_px_rectified=0.6` 为声明值（=2×v0，覆盖 quad 角点拟合系统项；无实测标定，属假设，后续应实测标定）**。
- 不确定度模型标签由 reader 按路径分支：全部解码记录实测为 `reader-v1-rectified-pixel-first-order`（矫正路径）。
- 解释器：`.venv` cpython 3.13.13（系统 python3=3.9 缺 StrEnum 不可用）。

## 输入溯源
- 24 原生窗口：`runs/l3_native/photos/r{1-4}c{1-6}.png`，由 `l3_crop.py` 自真实照片（微信图片_20261128160608_129_4.jpg）程序化裁剪，物理分辨率约 437–491 px/边，窗口内无外来暗像素。
- Run A 输入 = `runs/l3/photos`（整数倍 LANCZOS 放大 2×/3×，为过 MIN_WINDOW=900 机械门槛；`l3_crop.py` 既定口径：内容为真实捕获像素重采样，不改 reader、不改阈值）。
- Run B 输入 = 原生分辨率；`--min-window 300` 仅放宽探针取景地板（非 reader 阈值），使原生窗口得以进入 reader。

## 边界与限制
- 24 码中 v1 原生解出 9/24；15 枚 fail-closed 拒读（`no_tag_found`），拒读偏置未放水。
- 已知限制沿 `rectify.py` 文档：大面积缺角/遮挡仍拒读；角点像素级量化噪声由声明 σ 承担。
- 本目录与 `l3_v1_native/` 的 JSON 证据与复算脚本已随本 lane 入库（2026-11-30 合并审查 P1 修复：证据可随候选树复核；.gitignore 对全局 `runs/` 规则做了仅限两个证据目录的定向再包含）。入库副本仅做机械脱敏（`<WORKSPACE>`=执行宿主检出根），原始文件 SHA-256：l3_v1/probe-results.json=`6557a31023c05a60a48ebad2284534cfb2140d4eca1f8e34de88e74332f447ea`、l3_v1/layout-consistency.json=`d426202d6aa9e515cffae2263dd24106150c2a10656ae0cd1da7fc67b5571af7`、l3_v1_native/probe-results.json=`11bc04d744c2bab88f8e1c99425d6d54dd2a9f6d4d8cd385fd81b8fc54f5c3d2`、l3_v1_native/layout-consistency.json=`75d60c4b58568145fe87be17f520929f28638fa5151a0e815d83792b3db38703`。
- 输入照片（`runs/l3_native/photos`、`runs/l3/photos`）与历史 probe 运行产物仍沿既有惯例留在工作区不入库（二进制大体量，溯源口径见 §输入溯源）。
- 复算前置（第三轮审查 P2 补充）：命令中 `<WORKSPACE>` 需先替换为宿主检出根；且依赖三份未入库工作区输入——`.tmp-l3v1/ctp_src_v1`（1025a87ad `ctp/src` 的 git archive 抽取树）、`ctp/probe/runs/l3_native/photos` 与 `runs/l3/photos`（输入照片，溯源见 §输入溯源）。
- 复算路径：`.venv/bin/python ctp/probe/b8_probe_v1.py --photos ctp/probe/runs/l3_native/photos --out ctp/probe/runs/l3_v1_native --min-window 300`；一致性核对 `ctp/probe/layout_check2.py`。
