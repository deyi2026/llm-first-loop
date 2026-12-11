---
method_id: adjudicate-lane-path-overlap-warning-before-advancing-status-c00567bc43d7
name: adjudicate-lane-path-overlap-warning-before-advancing-status
description: When a registration/coordination receipt succeeds but appends a path-overlap warning naming another in-flight entity, treat it as a decision fork: neither advance status immediately nor stop. Resolve the named entity with one scoped authoritative lookup (event stream / records) to read its owning goal, topic refs, and branch. True conflict = same deliverable/topic; benign = overlap confined to shared registration surfaces while ownership differs. Proceed only on benign; hold and report on conflict; never modify the other entity.
aliases: 路径重叠告警先查明再推进, 共享治理目录算不算重复开发, lane 撞路径怎么判断, 同名提交清单文件撞车, 注册回执提示重叠别急着停或盲进
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9ac827f1-89a9-46ad-b045-12f04caa354b:0:a2205483a279e18e43c8
evidence_refs: learning:learn:429133be9867
created_at: 2026-11-27T04:56:04.590270+08:00
updated_at: 2026-11-27T04:56:04.590270+08:00
---
## Trigger
A registration receipt (e.g. lane_open) returns success but carries a path-overlap/conflict warning naming another in-flight entity that shares declared paths, while the task contract says conflict→stop, no duplicates, don't change other lanes.

## Discriminator
The named entity's ownership identifiers read from records BEFORE advancing: its goal ID, topic/plan refs, branch and head. Same topic and same exact deliverable ⇒ true conflict; overlap only via a broadly-listed shared registry/registration directory while goal/topic/branch differ ⇒ benign. The shared-path list alone never decides.

## Short path
- Read the receipt fully; treat the overlap warning as a fork — pause the status advance instead of blindly proceeding or halting.
- Do one scoped lookup of the named entity (event stream / lane records); the unknown is: same deliverable or not.
- Classify from its goal ID, topic refs, branch, head: same-topic duplicate vs directory-level registration-surface overlap.
- Benign → advance status with the exact returned version and record the adjudication in the final report.
- True conflict or ambiguous → stop/hold, surface to the user, create no duplicates, touch no other entity.

## Stop conditions
- Overlapping entity proves same-topic/same-deliverable → stop per contract and report the conflict.
- Ownership lookup is ambiguous or unavailable → fail-closed hold; do not assume benign.
- Registration chain fully recorded with actual IDs/versions → end promptly.

## Verification
- Cite the overlapping entity's differing goal ID/topic refs/branch from the lookup in the final report.
- Confirm the shared paths are registration/governance surfaces, not files both entities actively edit.
- Confirm zero writes to the other entity: no duplicate registration, no modification of its records.

## Counterexamples
- The shared exact path is the other entity's own deliverable (both produce the same submission manifest or the same source file) → true duplicate development: stop/hold, do not advance.
- Overlap is on actively-edited source/test files between differently-owned entities → concurrent-edit risk: coordinate or hold before advancing even though topics differ.
- Records cannot establish the other entity's ownership/topic → treat as unresolved conflict and hold rather than classify as benign.
