---
title: 沙盒内装 CLI 工具：TMPDIR 与 XDG_*/STATE 必须全部改道工作区，否则必失败
scenario: 在 LFL 的 macOS sandbox-exec 环境（写权限仅限工作区与缓存目录）里安装第三方 CLI（Strata 的 install.sh / strata launch）。
root_cause: "沙盒对 ~/.local、/var/folders 下的 $TMPDIR 一律 EPERM；很多安装器默认写 ~/.local/bin、~/.local/share、~/.local/state 并在 mktemp 下解包，任一路径被拒就整条失败，且报错措辞像\"权限被锁/需 repair-access\"，容易误判成安装器缺陷。"
solution: 先在一条命令里导出全部改道变量再跑安装器：TMPDIR、XDG_DATA_HOME、XDG_CACHE_HOME、XDG_CONFIG_HOME、XDG_STATE_HOME（最易漏，很多工具在启动阶段才写）、以及工具自有的 STRATA_DATA_DIR/STRATA_BIN_DIR，全部指向工作区子目录；把这一组写进可 source 的 env.sh 复用。判据：安装器报 EPERM 且路径在 $HOME 下 → 先补对应 XDG 变量，不要急着重试或去申请提权。
evidence: "实测三次安装：①无改道 → mktemp 失败（/var/folders/.../strata-install.XXX: Operation not permitted）；②只设 STRATA_DATA_DIR → 解包成功但 update --check 子进程写 ~/.local/share/strata EPERM；③加 XDG_DATA_HOME/CACHE/CONFIG → 签名校验通过安装成功，但 launch 阶段又因 ~/.local/state/strata EPERM 退出码 5；④补 XDG_STATE_HOME 后 launch 成功并起服务。环境 Apple M5 Max/macOS 26.5.1，sandbox-exec 写边界=工作区。"
tags: [sandbox, macos, cli-install, xdg, tmpdir]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T17:54:34.842051+08:00"
updated_at: "2026-11-27T17:54:34.842051+08:00"
---