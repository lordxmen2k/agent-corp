"""Watch a workspace file for a while: does it vanish and come back?"""
import os
import sys
import time

p = sys.argv[1]
secs = int(sys.argv[2]) if len(sys.argv) > 2 else 60
miss = 0
seen = set()
last = None
t0 = time.time()
while time.time() - t0 < secs:
    try:
        st = os.stat(p)
        key = (st.st_ino, st.st_size, int(st.st_mtime))
        if key != last:
            seen.add(key)
            last = key
    except FileNotFoundError:
        miss += 1
    time.sleep(0.2)
print(f"checks={int(secs*5)} misses={miss} distinct_states={len(seen)}")
for k in sorted(seen):
    print("  inode/size/mtime:", k)
d = os.path.dirname(p)
try:
    print("dir now:", sorted(os.listdir(d)))
except Exception as e:
    print("dir err:", e)
