"""
Estimates whether the inference model (encoder + decoder + SED head) fits
a microcontroller, by default the nRF5340 application core (Cortex-M33,
128 MHz, 512 KB RAM, 1 MB flash). No training data or weights needed.

It runs one dummy clip, records every intermediate tensor, and computes
the peak memory of tensors that must be alive at the same time -- the
same liveness planning TFLite Micro uses for its tensor arena. BatchNorm,
ReLU, sigmoid and residual adds are treated as fused into the preceding
op (as after int8 conversion); concatenations, pads and skip connections
are not.

These are estimates: the real arena, scratch buffers and latency must be
measured with the deployment toolchain (TFLite Micro / Edge Impulse).

Usage:
    python estimate_mcu.py                                    # current config.py
    python estimate_mcu.py --clip-seconds 2 --n-mfcc 24 --decoder-stages 2
"""

import argparse
from collections import defaultdict

import torch
from torch.utils._python_dispatch import TorchDispatchMode
from torch.utils._pytree import tree_leaves
from torch.utils.flop_counter import FlopCounterMode

import config

# Ops a deployed int8 graph fuses into the op that produced their input.
_FUSABLE = ("_native_batch_norm_legit_no_training", "aten.relu", "aten.sigmoid", "aten.add.Tensor",
            "aten.clamp", "aten.hardtanh")


class _Recorder(TorchDispatchMode):
    """Logs (op, module, input buffers, output buffers) for every aten op."""

    def __init__(self, module_stack):
        super().__init__()
        self.ops, self.keep, self.module_stack = [], [], module_stack

    def __torch_dispatch__(self, func, types, args=(), kwargs=None):
        out = func(*args, **(kwargs or {}))
        ins = [t for t in tree_leaves((args, kwargs)) if isinstance(t, torch.Tensor)]
        outs = [t for t in tree_leaves(out) if isinstance(t, torch.Tensor)]
        self.keep.extend(outs)   # keep alive so no storage address is reused
        self.ops.append((str(func), self.module_stack[-1] if self.module_stack else "",
                         [_key(t) for t in ins],
                         [(_key(t), t.numel() if t.is_floating_point() else 0) for t in outs]))
        return out


def _key(t):
    return t.untyped_storage().data_ptr()


def trace_buffers(model, example):
    """Return {buffer: [elements, first_op, last_op, created_by]} and op count."""
    stack = []
    hooks = []
    for name, module in model.named_modules():
        hooks.append(module.register_forward_pre_hook(lambda m, i, n=name: stack.append(n)))
        # A forward hook must return None, or it would replace the module output.
        hooks.append(module.register_forward_hook(lambda m, i, o: (stack.pop(), None)[1]))
    weights = {_key(p) for p in list(model.parameters()) + list(model.buffers())}

    recorder = _Recorder(stack)
    with torch.no_grad(), recorder:
        output = model(example)
    for hook in hooks:
        hook.remove()

    last_read = {}
    for i, (_, _, ins, _) in enumerate(recorder.ops):
        for k in ins:
            last_read[k] = i

    alias = {}                     # fused output key -> buffer it was written into
    members = defaultdict(set)     # buffer -> every storage key that lives in it

    def root(k):
        while k in alias:
            k = alias[k]
        return k

    buffers = {_key(example): [example.numel(), -1, 0, "input MFCC clip"]}
    members[_key(example)].add(_key(example))
    for i, (func, module, ins, outs) in enumerate(recorder.ops):
        acts = [root(k) for k in ins if k not in weights]
        for k in acts:
            buffers[k][2] = i
        for k, n in outs:
            if k in weights or n == 0:
                continue
            if k in buffers or root(k) in buffers:
                buffers[root(k)][2] = i                      # in-place op / view of a live buffer
                continue
            # A fused elementwise op may overwrite an input buffer of the same
            # size only if nothing reads that buffer after this op.
            fused_into = next((a for a in acts if buffers[a][0] == n
                               and max(last_read.get(m, -1) for m in members[a]) == i), None)
            if any(tag in func for tag in _FUSABLE) and fused_into is not None:
                alias[k] = fused_into
                members[fused_into].add(k)
                buffers[fused_into][2] = max(buffers[fused_into][2], last_read.get(k, i))
            else:
                buffers[k] = [n, i, i, f"{module or '(top)'} :: {func.split('.')[1]}"]
                members[k].add(k)
    buffers[root(_key(output))][2] = len(recorder.ops)        # output lives to the end
    return buffers, len(recorder.ops)


def peak_memory(buffers, n_ops):
    best, best_at = 0, 0
    for i in range(-1, n_ops + 1):
        live = sum(n for n, first, last, _ in buffers.values() if first <= i <= last)
        if live > best:
            best, best_at = live, i
    at_peak = sorted(((n, name) for n, first, last, name in buffers.values() if first <= best_at <= last),
                     reverse=True)
    return best, at_peak


def weight_bytes(model, bytes_per_weight):
    """Conv/linear weights at bytes_per_weight, biases as int32; BatchNorm folds away."""
    total = 0
    for module in model.modules():
        if isinstance(module, (torch.nn.Conv2d, torch.nn.ConvTranspose2d, torch.nn.Linear)):
            total += module.weight.numel() * bytes_per_weight
            out_channels = module.weight.shape[1] if isinstance(module, torch.nn.ConvTranspose2d) \
                else module.weight.shape[0]
            total += 4 * out_channels   # bias (conv bias or folded BatchNorm shift)
    return total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clip-seconds", type=float, default=config.CLIP_DURATION)
    parser.add_argument("--n-mfcc", type=int, default=config.N_MFCC)
    parser.add_argument("--decoder-stages", type=int, default=config.DECODER_FREQ_UP_STAGES,
                        help="DECODER_FREQ_UP_STAGES (0-3)")
    parser.add_argument("--bytes", type=int, default=1, help="bytes per value: 1 = int8, 4 = float32")
    parser.add_argument("--ram-kb", type=float, default=512, help="nRF5340 app core RAM")
    parser.add_argument("--flash-kb", type=float, default=1024, help="nRF5340 app core flash")
    parser.add_argument("--ram-reserve-kb", type=float, default=128,
                        help="RAM kept for Zephyr, BLE host, stacks (assumption)")
    parser.add_argument("--flash-reserve-kb", type=float, default=350,
                        help="flash kept for Zephyr, BLE stack, app code (assumption)")
    parser.add_argument("--mhz", type=float, default=128, help="core clock")
    args = parser.parse_args()

    # Override config before model.py reads it at import time.
    config.CLIP_DURATION = args.clip_seconds
    config.CLIP_LENGTH = int(config.SAMPLE_RATE * config.CLIP_DURATION)
    config.CLIP_HOP_LENGTH = int(config.CLIP_LENGTH * (1 - config.CLIP_OVERLAP))
    config.N_FRAMES = config.CLIP_LENGTH // config.HOP_LENGTH
    config.N_MFCC = args.n_mfcc
    config.DECODER_FREQ_UP_STAGES = args.decoder_stages
    levels = 2 ** len(config.STAGE_CHANNELS)
    if config.N_MFCC % levels:
        parser.error(f"--n-mfcc must be a multiple of {levels} (the encoder halves it "
                     f"{len(config.STAGE_CHANNELS)} times), e.g. 16, 24, 32 or 40")
    from model import BSSEDUNet, DeployModel, DECODER_ROWS

    model = DeployModel(BSSEDUNet()).eval()
    example = torch.zeros(1, config.N_FRAMES, config.N_MFCC)
    with FlopCounterMode(display=False) as counter, torch.no_grad():
        model(example)
    macs = counter.get_total_flops() / 2
    params = sum(p.numel() for p in model.parameters())

    buffers, n_ops = trace_buffers(model, example)
    peak_values, at_peak = peak_memory(buffers, n_ops)
    arena_kb = peak_values * args.bytes / 1024
    audio_kb = config.CLIP_LENGTH * 2 / 1024          # int16 audio for one clip
    ram_total_kb = arena_kb + audio_kb + args.ram_reserve_kb
    flash_model_kb = weight_bytes(model, args.bytes) / 1024
    flash_total_kb = flash_model_kb + args.flash_reserve_kb
    dtype = {1: "int8", 4: "float32"}.get(args.bytes, f"{args.bytes}-byte")

    print(f"\nConfig: {config.CLIP_DURATION:g} s clip ({config.N_FRAMES} frames) x {config.N_MFCC} MFCC, "
          f"DECODER_FREQ_UP_STAGES={config.DECODER_FREQ_UP_STAGES} ({DECODER_ROWS} rows), {dtype}")
    print(f"Parameters: {params:,}    MACs per clip: {macs / 1e6:.1f} M    FLOPs: {2 * macs / 1e6:.1f} M")

    print(f"\nRAM (budget {args.ram_kb:.0f} KB)")
    print(f"  tensor arena (peak live activations)  {arena_kb:8.1f} KB")
    print(f"  audio buffer (int16, one clip)        {audio_kb:8.1f} KB")
    print(f"  reserve: Zephyr + BLE + stacks        {args.ram_reserve_kb:8.1f} KB  (assumption)")
    print(f"  total                                 {ram_total_kb:8.1f} KB  "
          f"{'FITS' if ram_total_kb <= args.ram_kb else 'DOES NOT FIT'}")
    print(f"\nFlash (budget {args.flash_kb:.0f} KB)")
    print(f"  model weights                         {flash_model_kb:8.1f} KB")
    print(f"  reserve: Zephyr + BLE + app           {args.flash_reserve_kb:8.1f} KB  (assumption)")
    print(f"  total                                 {flash_total_kb:8.1f} KB  "
          f"{'FITS' if flash_total_kb <= args.flash_kb else 'DOES NOT FIT'}")

    clip_seconds = config.CLIP_DURATION
    fast, slow = macs / (args.mhz * 1e6 * 1.0), macs / (args.mhz * 1e6 * 0.3)
    print(f"\nLatency guess at {args.mhz:.0f} MHz (0.3-1.0 int8 MAC/cycle, CMSIS-NN): "
          f"{fast:.2f}-{slow:.2f} s per {clip_seconds:g} s clip "
          f"({'real time' if slow <= clip_seconds else 'maybe real time' if fast <= clip_seconds else 'slower than real time'})"
          f"  -- very rough, measure on the device")

    print("\nLargest tensors alive at the RAM peak:")
    for n, name in at_peak[:6]:
        print(f"  {n * args.bytes / 1024:8.1f} KB  {name}")


if __name__ == "__main__":
    main()
