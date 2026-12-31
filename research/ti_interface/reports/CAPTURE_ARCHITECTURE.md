# Capture Architecture

```
START_* -> SnifferStartTimeStamp100ns
Producer: busy loop FB/16 -> assemble packet -> Queue + .pda write -> AutoResetEvent
Consumer: WaitOne -> Dequeue -> UI UpdateMessageTableDelegate
Measurement charts: 300ms timer snapshots Saved* lists
STOP: cancel workers, FB stop, clear queue
```

`PrintDebug` is empty — release builds do not emit producer diagnostics.
