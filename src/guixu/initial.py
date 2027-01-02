"""Pin all mainnet reads to one hash and import only proven state, without transactions."""

import time
from functools import partial
from urllib.error import HTTPError

from . import assets, fork, inventory, portfolio, runtime, sandbox, snapshot, statement
from .mainnet import RPCFailure
from .protocol import digest, raw


class Incomplete(ValueError):
    pass


def reason(exc):
    if isinstance(exc, (Incomplete, RPCFailure)):
        return str(exc)
    text = str(exc)
    if "RPC" in text or "HTTP" in text:
        return "只读 RPC 不可用或不支持该区块，请稍后重试。"
    if "mainnet" in text or "block header" in text:
        return "网络或区块头校验失败。"
    if isinstance(exc, KeyError | TypeError) or "missing" in text or "incomplete" in text:
        return "所需数据、证明或依赖不完整。"
    if isinstance(exc, OSError) or "Bogota" in text:
        return "本地执行器无法完成只读重放。"
    return "证明无效或链上与本地状态不一致。"


class ProofReader:
    """One build only. Cache raw responses, never the result of proof verification."""

    def __init__(self, progress=None):
        self.progress = progress or (lambda _: None)
        self.cache = {}
        self.retries = []
        self.stats = {"requests": 0, "reused": 0, "elapsedMs": 0}

    def __call__(self, request, url, method, address, slots, tag):
        if method != "eth_getProof" or tag.get("requireCanonical") is not True:
            raise Incomplete("需固定规范区块并获取账户证明。")
        key = (url, tag["blockHash"], address, tuple(slots))
        if key in self.cache:
            self.stats["reused"] += 1
            return self.cache[key]
        retry = False
        while True:
            self.stats["requests"] += 1
            token = runtime.PROOF_RETRY.set(retry)
            started = time.monotonic()
            try:
                proof = request(url, method, address, slots, tag)
            except RPCFailure as exc:
                cause = exc.__cause__
                if (
                    len(self.retries) >= 3
                    or any(retry["address"] == address for retry in self.retries)
                    or not isinstance(cause, HTTPError)
                    or cause.code not in (500, 502, 503, 504)
                ):
                    raise
                retry = True
                self.retries.append({"address": address, "http": cause.code})
            else:
                self.cache[key] = proof
                return proof
            finally:
                runtime.PROOF_RETRY.reset(token)
                self.stats["elapsedMs"] += round((time.monotonic() - started) * 1000)
            self.progress("节点暂时不可用，正在同一区块重试一次证明请求")
            time.sleep(1)


def build(url, wallet, row, save=None, *, proofs=None, discover=False, profile=None):
    profile = profile or runtime.ReadProfile()
    proofs = proofs or ProofReader()
    progress = proofs.progress
    address = wallet["address"].lower()
    head = wallet["header"]
    tag = {"blockHash": head["hash"], "requireCanonical": True}
    with profile.stage("hydrate"):
        executable = sandbox.engine_path()
        python = executable.with_name("python")
        alloc = {address: row}
        code = row["code"]
        if code.startswith("0xef0100") and len(code) == 48:
            target = "0x" + code[8:]
            delegate = fork.account(url, target, tag)
            if target == address or delegate["code"] == "0x":
                raise Incomplete("委托目标缺失或无可验证代码。")
            alloc[target] = delegate
        plan = fork.default_plan(1, address)
        if not plan:
            raise Incomplete("只读查询清单缺失。")
        payload = {
            "header": head,
            "caller": address,
            "alloc": alloc,
            "queries": [{"to": q["to"], "data": q["data"]} for q in plan],
        }
        # Discovery is provisional. Prove every requested account and slot before import.
        progress("正在补齐合约代码和存储")
        fork.hydrate(url, payload, python, tag=tag)

        # The receiver balance is a separate proof requirement, never assume zero.
        if (
            assets.WETH in alloc
            and code == "0x"
            and digest(raw(alloc[assets.WETH]["code"])).hex() == assets.CODE_HASH
        ):
            key = assets.slot(assets.RECEIVER, "3")
            value = fork.rpc(url, "eth_getStorageAt", assets.WETH, hex(int(key, 16)), tag)
            raw(value, 32)
            alloc[assets.WETH]["storage"][key] = value

    selected = None
    if discover and code == "0x":
        with profile.stage("discover"):
            alloc, selected = inventory.expand(url, head, address, alloc, progress)

    with profile.stage("proofs"):
        # Only transport failures may be retried. Re-verify even a cache hit.
        for index, addr in enumerate(alloc, 1):
            progress(f"正在核验账户和存储证明 · {index}/{len(alloc)}")
            try:
                fork.prove(url, head, addr, alloc[addr], proof_reader=partial(proofs, fork.rpc))
            except (ValueError, KeyError, TypeError) as exc:
                raise Incomplete(
                    f"依赖 {addr} 核验失败。区块 {int(head['number'], 16)} {head['hash']} · "
                    + reason(exc)
                    + f"（本次构建已重试 {len(proofs.retries)} 次）"
                ) from exc

    with profile.stage("replay") as metrics:
        progress("正在导入沙盒并重放只读查询")
        output = sandbox.import_alloc(executable, head, alloc)
        if output["result"].get("blockException"):
            raise Incomplete("沙盒导入发生区块异常。")
        restored = snapshot.checked_alloc(alloc, output)
        # Only views from this build's provider, canonical block, caller and
        # proven allocation qualify. Never reuse candidate screening responses.
        confirmed = inventory.confirm(head, restored, address, selected) if selected else {}
        results = portfolio.execute(dict(payload, alloc=restored), python)

        def reference(q):
            key = (q["to"], q["data"])
            if key in confirmed:
                return {"value": confirmed[key], "error": None}
            return fork.call(url, address, q, tag)

        references = fork.parallel(reference, plan)
        metrics["reusedCalls"] = sum((q["to"], q["data"]) in confirmed for q in plan)
        checks = []
        for q, ref, result in zip(plan, references, results, strict=True):
            if (
                ref["error"]
                or result["error"]
                or not result["value"]
                or len(raw(ref["value"])) != 32
            ):
                raise Incomplete(q["label"] + " 返回缺失、异常或调用回退。")
            if raw(ref["value"]) != raw(result["value"]):
                raise Incomplete(q["label"] + " 主网与沙盒返回值不一致。")
            checks.append(
                {
                    "label": q["label"],
                    "contract": q["to"],
                    "value": str(int(result["value"], 16)),
                }
            )
        if sandbox.local_roots(address, restored[address])[0] != raw(
            wallet["proof"]["storageHash"], 32
        ):
            raise Incomplete("钱包自身存储未完整还原，无法确认全部初始状态。")
    if save and code == "0x" and not restored[address]["storage"]:
        save(
            {
                "address": address,
                "header": head,
                "alloc": restored,
                "root": output["result"]["stateRoot"],
                "proofRetries": proofs.retries,
                "proofStats": proofs.stats,
                "readProfile": profile.summary(),
                "inventory": selected,
                "queries": payload["queries"],
                "labels": [q["label"] for q in plan],
                "values": [r["value"] for r in references],
            }
        )
    return {
        "status": "VERIFIED_SCOPE",
        "proofRetries": proofs.retries,
        "proofStats": proofs.stats,
        "inventory": selected,
        "proofScope": statement.proof_scope(restored),
        "accounts": len(restored),
        "slots": sum(len(r["storage"]) for r in restored.values()),
        "walletStorageComplete": True,
        "checks": checks,
        "mainnetRoot": head["stateRoot"],
        "localRoot": output["result"]["stateRoot"],
    }
