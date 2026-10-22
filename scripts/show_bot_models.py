"""Print the bot rows the company runtime uses for its model chains."""
import sqlite3

c = sqlite3.connect("/data/control-plane.sqlite")
c.row_factory = sqlite3.Row
cols = [r[1] for r in c.execute("PRAGMA table_info(bot_models)")]
print("columns:", cols)
for r in c.execute("select * from bot_models"):
    d = dict(r)
    print("---")
    for k in ("name", "model_chain", "thinking_mode_override", "preferred_model"):
        if k in d:
            print(f"  {k}: {d[k]}")
