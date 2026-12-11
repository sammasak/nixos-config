# 0089: lenovo's Ollama forward is ssh alone, ended by its own keepalives

## Context

lenovo forwards localhost:8080 to the llm-gateway's keyless Ollama listener on acer for Pi and factum. A wrapper
probed the forward over HTTP every 10 s and exited after three failed connections, so `Restart=always` would
restart it: `kubectl port-forward` kept listening after its pod was gone (#84). The forward has been `ssh -L`
since the gateway moved to acer.

## Decision

The unit runs ssh itself with `ExitOnForwardFailure=yes`, `ServerAliveInterval=20` and `ServerAliveCountMax=3`:
ssh exits when its session to acer is dead, and `Restart=always` brings it back.

## Consequence

A dead session ends in about 60 s rather than 30 s. A live session to an acer whose gateway is down keeps running,
as restarting ssh cannot fix that; the caller sees the connection refused.

## Superseded

Ollama, the gateway's keyless listener and this forward are gone (#1393, #1394, #1395): Pi and pi-harness
reach the llm-gateway on acer directly, and Paddock on asus (`homelab/local`) is the only local model.
