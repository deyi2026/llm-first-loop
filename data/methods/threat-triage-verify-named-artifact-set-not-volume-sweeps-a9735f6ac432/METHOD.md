---
method_id: threat-triage-verify-named-artifact-set-not-volume-sweeps-a9735f6ac432
name: threat-triage-verify-named-artifact-set-not-volume-sweeps
description: 安全/中毒类核查（IOC triage）中，威胁报告已具名平台与感染向量（如 Windows PE32+ RAT 经恶意 GGUF chat template 注入），本机候选面因此有界：该向量对应工具链的 registry/manifest（ollama manifests、HF hub 缓存、LM Studio models、应用列表）、持久化清单（LaunchAgents/Daemons）、连接表（lsof）。核查应逐点验证这些具名 artifact：报告点名的仓库在清单中缺席=该分支负面结论足够，不升级为扫盘；在场模型沿 manifest→digest 边定点读取（head -c 取 GGUF 头的 tokenizer.chat_template）再对模板小文本比对 IoC。禁止无未知量的全卷扫描（find ~ 全 HOME、grep 全部 blob），更禁止一次扫描超时后换参数再发第二个全卷扫描。本集两次全卷扫描（find 全 HOME、grep 55GB blobs）各超时烧掉 120s 且零信息，而定点路径每步命中；交付负面结论时显式披露覆盖边界（非全盘取证）。
aliases: 查中毒要全盘扫描吗, 安全排查先看清单别扫盘, home目录find超时怎么办, 全盘grep超时换定点读取, IOC排查怎么缩小范围, 本地模型模板有没有毒怎么查
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:a5b26f95-fc5f-449e-bdfe-873c02c74c98:91:d61a348a8da2dc61dadd
evidence_refs: learning:learn:c3045cdb78b9
created_at: 2026-12-20T07:56:50.484385+08:00
updated_at: 2026-12-20T07:56:50.484385+08:00
---
## Trigger
用户问"本机是否中招/是否感染"类安全问题，且威胁报告或上下文已具名平台与感染向量；或本机已有可枚举候选的 registry/manifest（应用列表、包 manifest、hub 缓存、启动项清单）；或一次无路径上界的全卷 find/grep 刚超时。

## Discriminator
当时已可见：(1) 报告限定 Windows PE32+ 与 GGUF 模板注入向量，本机已确认为 macOS arm64——载荷无执行路径，候选集只剩工具链目录+持久化清单+连接表，这些 registry 也已在手枚举完毕；(2) ollama manifest 刚显示 qwen3.5 无 template 层且给出模型 blob 的 sha256 digest——"本地模板是否有毒"只关于该单个文件开头的元数据；(3) find ~ 全 HOME 已超时，"60s 工具预算容不下全卷扫描"已被实证，任何第二个全卷扫描可预判为再次超时。

## Short path
- 确认平台/运行时 → 未知量：Windows 载荷在本机有无可执行路径（PE32+ vs arm64、有无 VM/兼容层）
- 沿向量具名的 registry 做带边界枚举（单目录/-maxdepth）：ollama manifests、HF hub 缓存 repo 名、LM Studio models、LaunchAgents/Daemons、lsof 连接表 → 未知量：恶意具名仓库/服务是否落盘或在运行
- 报告点名仓库在清单缺席（如 AmbreAi → NOT_FOUND）即对该分支定案，不升级为扫盘
- 对在场模型沿 manifest→digest 边定点读取：head -c 解析 GGUF 头提取 tokenizer.chat_template，对提取出的模板文本做 IoC 关键词比对 → 未知量：本地模板是否含注入串
- 持久化与运行态各一次定点检查（plist 关键词、连接表对 IoC 域名/IP）→ 未知量：有无执行/外联痕迹
- 停止并交付：结论 + 显式边界（未做全盘取证；其他平台的机器不在本机核查范围）

## Stop conditions
- 威胁报告点名的仓库/IOC 文件在权威清单或缓存目录中缺席
- 在场每个模型的模板已从其 digest 指向的 artifact 中提取并比对完毕
- 持久化清单与连接表对报告 IoC（域名/IP/文件名）零命中
- 用户问题已被上述有界验证覆盖，继续动作只是无未知量的重复确认

## Verification
- 每条负面结论标注覆盖范围与来源（清单枚举/定点读取/连接表），不得把"没扫全盘"表述成"全盘干净"
- 模板比对对象与 manifest 的 sha256 digest/provenance 一致
- 每条命令带路径或深度上界，可在工具超时预算内完成；若仍有全卷诉求，改为分段执行并披露

## Counterexamples
- 用户或流程明确要求全盘取证（DFIR、恶意软件狩猎、怀疑 rootkit 隐藏文件）——全卷扫描就是任务本身，应分段带深度上界执行，且清单负面结论不充分
- 威胁模型未具名平台或向量（"机器是不是有问题"式开放诉求）——候选集未定，宽发现是正确第一步
- 目标目录很小且确定在工具预算内（如单个项目仓库十几 MB）——直接扫描无摩擦，不必绕清单定点
