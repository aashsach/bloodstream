# Concurrent pipeline workers

The `voicecore` package exposes two ways to compose frame transformations. Both use `pipeline.Worker`. Implement `apply(worker, frame, direction)` to return one frame for each data frame. Workers are shareable and receive the original direction. Downstream visits stages from first to last and upstream reverses that order. Start, interrupt, cancel and end frames bypass transformations.

## Parallel branches

Use `pipeline.parallel(input, branches, direction, capacity)` to process a finite slice of frames through several independent branches. Each `pipeline.Branch<T>` holds a vector of stages of the same worker type. A worker enum can implement several different transformations. Each branch gets the same batch, and branches run concurrently. All branches finish one batch before the next starts.

The returned `pipeline.Batch` contains one output vector per branch in declaration order. Frames within each output retain input order. Stage events describe each batch in branch and execution order, with the branch index, stage index and number of frames in that batch. Capacity bounds the batch size. The full results stay in memory. Lifecycle frames pass through like markers, so supply only the intended finite input.

## Asynchronous stages

Use `pipeline.pump(stages, direction, input, output, capacity)` for an ongoing stream. Each worker has its own task and a bounded FIFO to the next worker. While one stage processes a frame, earlier stages can process subsequent frames. The slowest stage limits throughput. A full output blocks its worker until space opens, eventually blocking the producer. Empty routes forward frames unchanged.

The caller owns two distinct channels and runs the producer, pump and consumer concurrently. Use positive capacities on both endpoints. The pump treats zero as one for internal links. With two stages and capacity one throughout, at most five frames can be outstanding inside the chain, including both endpoint queues, the internal link and one frame per worker.

The following example assumes `stages` is a vector of shareable workers and `frames_in` is a finite vector of frames. Run it inside a function with `std.tasks.Tasks`, backed by the native `std.tasks.PoolTasks` provider.

```blood
let input = std.sync.Channel.new<frames.Frame>(1)
let output = std.sync.Channel.new<frames.Frame>(1)
defer std.sync.Channel.release(move input)
defer std.sync.Channel.release(move output)
let results: Vec<frames.Frame> = []
scope {
    let run = fork { pipeline.pump(stages, .Downstream, input, output, 1) }
    let source = fork {
        for frame in frames_in {
            if input.send(frame.clone()) is .Err(_) { break }
        }
        std.sync.Channel.close(input)
    }
    loop {
        let frame = try { output.recv()? } catch { std.sync.ChannelClosed {} => break }
        results.push(move frame)
    }
    std.tasks.Task.join_ok(move source)
    std.tasks.Task.join_ok(move run)
}
```

End and cancel travel in FIFO order and terminate the stream, including when a worker generates the terminal frame. Interrupt passes through and the stream continues. Closing the input drains accepted work. The pump closes both endpoints when it finishes. Release channel handles after all tasks have exited.

For immediate shutdown, cancel the pump task with `std.tasks.Task.cancel(move run)` and let its scope join. This wakes channel waits even on an idle input. A worker already executing must finish its current call before it can stop. Closing a full sink releases blocked senders. If the source is idle, close it too or use task cancellation.

See [the async tests](../core/pipeline/async_tests.blood) for capacity-one cancellation and backpressure and [the pipeline tests](../core/pipeline/pipeline_tests.blood) for parallel worker examples.
