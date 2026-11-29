import json
ROOT = '<WORKSPACE>'
id_map = json.load(open(f'{ROOT}/ctp/probe/registry/index_to_target_id.json'))
registered = set(id_map.keys())  # {'0','3','8','9'} 工具回执

def expected_index(r, c):
    return (r - 1) * 6 + (c - 1)  # L3 印刷张：4×(2×3) 拼版位，码 0..23 行主序（13/13 解码位置一致确立）

def check(results_path, out_path):
    d = json.load(open(results_path))
    rows, fake, match, anomalies = [], 0, 0, []
    for r in d['records']:
        parts = r['file'].replace('.png', '').split('c')
        R, C = int(parts[0][1:]), int(parts[1])
        exp = expected_index(R, C)
        entry = {'file': r['file'], 'board_copy_row': R, 'slot_col': C, 'expected_index': exp}
        if not r.get('ok'):
            entry.update({'decoded': False, 'reject_code': r.get('code'), 'verdict': 'rejected_failclosed'})
            rows.append(entry); continue
        ti, res, lid = r.get('target_index'), r.get('resolution'), r.get('logical_id')
        entry.update({'decoded': True, 'decoded_index': ti, 'resolution': res, 'logical_id': lid})
        if ti != exp:
            fake += 1; entry['verdict'] = 'FAKE_ID_INDEX_MISMATCH'
            rows.append(entry); continue
        match += 1
        if str(exp) in registered:
            ok = (res == 'resolved' and lid == id_map[str(exp)])
            entry['verdict'] = 'match_resolved' if ok else 'ANOMALY_REGISTRY'
            if not ok:
                anomalies.append({'file': r['file'], 'issue': f'registered {exp} but resolution={res} lid={lid}'})
        else:
            ok = (res == 'unresolved' and lid is None)
            entry['verdict'] = 'match_unresolved' if ok else 'ANOMALY_UNEXPECTED'
            if not ok:
                anomalies.append({'file': r['file'], 'issue': f'unregistered {exp} but resolution={res} lid={lid}'})
        rows.append(entry)
    summary = {'results': results_path, 'total': len(d['records']),
               'decoded': sum(1 for e in rows if e.get('decoded')), 'decoded_match': match,
               'fake_id_count': fake, 'rejected_failclosed': sum(1 for e in rows if e['verdict'] == 'rejected_failclosed'),
               'anomalies': anomalies,
               'criterion': 'expected_index=(row-1)*6+(col-1), registered={0,3,8,9} per registry/index_to_target_id.json',
               'layout_consistent_no_fake_id': fake == 0 and not anomalies}
    json.dump({'summary': summary, 'records': rows}, open(out_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print(out_path, '->', json.dumps(summary, ensure_ascii=False))

check(f'{ROOT}/ctp/probe/runs/l3_v1/probe-results.json', f'{ROOT}/ctp/probe/runs/l3_v1/layout-consistency.json')
check(f'{ROOT}/ctp/probe/runs/l3_v1_native/probe-results.json', f'{ROOT}/ctp/probe/runs/l3_v1_native/layout-consistency.json')
