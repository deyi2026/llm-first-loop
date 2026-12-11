---
method_id: locate-produced-artifact-via-producer-source-constants-before-path-guess-baab88ea6ad5
name: locate-produced-artifact-via-producer-source-constants-before-path-guesses
description: 签发/写入方刚返回成功回执（如 SIGNED）但回执未含产物落盘路径时，写在哪里是由生产者程序源码里的路径常量（base 目录、leases/states/bindings 等子目录、写文件调用）定义的事实，不是可以猜的。正确顺序：用精确产物 id 一次定点读生产者源码提取常量→解析为绝对路径直读文件并核完整性绑定；若 grep 只见相对片段未见常量值，才降级为一次按精确 id、限定受信根的有界搜索。严禁在读源码之前连续探测凭印象假设的兄弟路径，也不在权威路径命中后做全盘『再确认』。
aliases: 签发器把租约写到哪个目录, 成功回执没给文件路径怎么找产物, 别猜目录先看写文件的那段代码, 定位签发产物落盘位置, grep 路径常量定位输出目录
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:7160:9099908f7ff85d77e238
evidence_refs: learning:learn:054771f2a979
created_at: 2026-12-07T21:18:43.105991+08:00
updated_at: 2026-12-07T21:18:43.105991+08:00
---
## Trigger
一个签发器/写入工具刚返回成功回执（SIGNED/approved/写入完成），回执未包含产物落盘路径，需要只读核验产物落盘与绑定；且生产者脚本/程序是本机可读的已知工件。

## Discriminator
产物写在哪里由生产者源码的路径常量唯一定义（一次 grep 可取），而任何凭印象的路径（state/、leases/ 等）没有任何 provenance。knowledge-at-time：第一次 'No such file or directory' 的 miss 回执在猜错当场就已证明当前路径是假设而非事实——该信号本身就把下一步从『换路径继续猜』改判为『转向生产者定义』。

## Short path
- 从成功回执取精确产物 id（lease_id），确认回执未给路径——唯一未知量：写到了哪个绝对路径
- 一次定点读生产者源码，提取路径常量与写目标（base 目录、leases/states/bindings 子目录、_create/write 调用）
- 常量可解析→按解析结果 ls/直读精确文件，核完整性绑定（state 哈希 vs 本地复算 canonical sha）后停止
- grep 只见相对片段、常量值未出现→降级为一次按精确 id 的有界搜索（限受信根/缓存/var），命中后回到上一步
- 全程在读源码完成前不花任何调用探测猜测路径；权威路径命中即停，不做全盘枚举复核

## Stop conditions
- 已按 producer 常量或有界搜索定位产物，且其完整性哈希与回执 id 核验一致
- 生产者源码不可读/封闭二进制→跳过源码步，直接做精确 id 有界搜索，不再回头读源码
- 在唯一权威路径确认产物不存在（fail-closed 体系）→这是签发状态的诊断信号，如实报告，不扩大搜索面

## Verification
- 文件内容中的 id 与回执 id 逐字一致（如 lease_id）
- state/账本中记录的完整性哈希与本地按 canonical 形态复算值 MATCH
- 绑定文档的 owner/session/lane 字段与回执及任务上下文一致

## Counterexamples
- 回执本身已给出落盘路径→直接读该路径，不要读源码
- 生产者不可读（闭源二进制/远端服务只回结果）→无常量可解析，改查其文档或做有界搜索
- 产物落在多方共写的共享目录、无单一 producer 程序→『源码定义位置』论证不成立，需按 store 寻址方案做发现
- 目标产物是旧版本签发器所写的历史遗留→当前源码常量不代表旧位置，需按版本对应的历史布局或直接有界搜索
