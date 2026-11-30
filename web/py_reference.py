"""web/egress.test.mjs가 비교할 파이썬 기준 결과(web/py_reference.json)를 만듭니다."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "model"))
import egress  # noqa: E402

out = {}
for ds in ("sample", "real"):
    data = ROOT / "web" / "data" / ds
    params = egress.load_params(data / "params.json")
    net = egress.load_network(data)
    out[ds] = {}
    for name, sc in params["scenarios"].items():
        out[ds][name] = egress.summarize(egress.simulate(net, params, sc), params, name, sc)
sys.path.insert(0, str(ROOT))
from validation import venue_plan  # noqa: E402

sample_show = json.loads((ROOT / "web/data/공연입력_예시.json").read_text())
real = ROOT / "web/data/real"
real_net, real_params = egress.load_network(real), egress.load_params(real / "params.json")
_, scenario, delays = venue_plan.layout(sample_show, real_net, real_params)
out["paired_show"] = venue_plan.compare(egress.simulate, real_net, real_params, scenario, delays)["조건별"]
(ROOT / "web" / "py_reference.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("web/py_reference.json 저장")
