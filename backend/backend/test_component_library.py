import sys, json, shutil, tempfile, os
sys.path.insert(0, '/sessions/practical-zealous-volta/mnt/outputs/op212')
import wuyu_component_library as L
inst = tempfile.mkdtemp()
src = 'wechat-3bd821c9e904666f'
shutil.copytree('/sessions/practical-zealous-volta/mnt/outputs/op212/lib2', f'{inst}/component-library/{src}')
ok = 0
lib = L.load(inst, src); assert lib and lib['_by_id']; ok+=1
assert L.load(inst, '../etc') is None and L.load(inst, 'material:x') is None and L.load(inst, None) is None; ok+=1
assert L.load(inst, src + ':p3')['source_id'] == src; ok+=1
cat = L.catalogue(lib); assert cat and all(r['type'] not in ('logo_area','other') for r in cat); ok+=1
frame = next(c for c in lib['components'] if c['type']=='title_bar')
assert L.resolve(lib, [frame['id'], 'bogus'], {'kind':'content','diagram_preset':'flow','number':3})[0]['type'] in L.PRIMARY_TYPES['flow']; ok+=1
a = L.resolve(lib, [], {'kind':'content','diagram_preset':'flow','number':3})[0]['id']
b = L.resolve(lib, [], {'kind':'content','diagram_preset':'flow','number':4})[0]['id']
print('rotation', a, b); ok+=1
assert L.resolve(lib, [], {'kind':'cover','number':1}) == []; ok+=1
rec = lib['components'][0]; assert L.crop_bytes(lib, rec)[:4] == b'\x89PNG'; ok+=1
assert L.crop_bytes(lib, {'crop':'../../library.json'}) is None; ok+=1
print('pass', ok)
