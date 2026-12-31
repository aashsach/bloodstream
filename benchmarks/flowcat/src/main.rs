// Exercise Flowcat's actual processor runtime. The socket adapter mirrors the
// Python reference's explicit turn boundaries and asymmetric PCM rates.
use async_trait::async_trait;
use flowcat_core::{
    AudioFrame, Direction, Envelope, Frame, FrameProcessor, Link, Pipeline, PipelineTask,
    PipelineTaskParams,
};
use futures_util::{SinkExt, StreamExt};
use std::sync::Arc;
use std::time::Duration;
use tokio::{net::TcpListener, sync::mpsc};
use tokio_tungstenite::{accept_async, tungstenite::Message};

enum Stage {
    Echo,
    Transcribe,
    Chat(Vec<String>),
    Synthesize { streaming: bool },
    Output(mpsc::Sender<Arc<AudioFrame>>),
}

#[async_trait]
impl FrameProcessor for Stage {
    fn name(&self) -> &str {
        match self {
            Self::Echo => "Echo",
            Self::Transcribe => "MockSTT",
            Self::Chat(_) => "MockLLM",
            Self::Synthesize { .. } => "MockTTS",
            Self::Output(_) => "Output",
        }
    }

    async fn process_frame(&mut self, env: Envelope, link: &Link) -> flowcat_core::Result<()> {
        let frame = match (self, env.direction, env.frame) {
            (Self::Echo, Direction::Downstream, Frame::InputAudio(a)) => Frame::OutputAudio(a),
            (Self::Transcribe, Direction::Downstream, Frame::InputAudio(_)) => {
                Frame::Transcription {
                    text: "Hello".into(),
                    user_id: "user".into(),
                    language: None,
                    final_: true,
                }
            }
            (Self::Chat(history), Direction::Downstream, Frame::Transcription { text, .. }) => {
                let reply = "Hello from Bloodstream".to_string();
                history.extend([text, reply.clone()]);
                Frame::Text(reply)
            }
            (Self::Synthesize { streaming }, Direction::Downstream, Frame::Text(_)) => {
                let pcm = if *streaming {
                    // One 500 Hz triangle period repeated for 240 ms at 24 kHz.
                    let period: Vec<i16> = (0..48)
                        .map(|i| {
                            let phase = (i + 12) % 48;
                            (phase.min(48 - phase) - 12) * 128
                        })
                        .collect();
                    period.repeat(120)
                } else {
                    vec![0; 1920]
                };
                Frame::OutputAudio(Arc::new(AudioFrame::mono(pcm, 24000)))
            }
            (Self::Output(tx), Direction::Downstream, Frame::OutputAudio(audio)) => {
                let _ = tx.send(audio).await;
                return Ok(());
            }
            (_, _, other) => other,
        };
        link.push(env.meta, frame, env.direction).await;
        Ok(())
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let (echo, streaming) = match std::env::args().nth(1).as_deref() {
        Some("echo") => (true, false),
        Some("mock") => (false, false),
        Some("stream-mock") => (false, true),
        _ => return Err("expected echo, mock or stream-mock".into()),
    };
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    println!("Listening on ws://{}", listener.local_addr()?);
    let (socket, _) = listener.accept().await?;
    socket.set_nodelay(true)?;
    let mut ws = accept_async(socket).await?;
    let (tx, mut rx) = mpsc::channel(1);
    let stages = if echo {
        vec![Stage::Echo]
    } else {
        vec![
            Stage::Transcribe,
            Stage::Chat(Vec::new()),
            Stage::Synthesize { streaming },
        ]
    };
    let pipeline = Pipeline::new(
        stages
            .into_iter()
            .chain([Stage::Output(tx)])
            .map(|s| Box::new(s) as Box<dyn FrameProcessor>)
            .collect(),
    );
    let task = PipelineTask::new(pipeline, PipelineTaskParams::default(), vec![]);
    let input = task.queue_sender();
    let worker = tokio::spawn(task.run());
    let mut samples = Vec::new();
    while let Some(msg) = ws.next().await {
        match msg? {
            Message::Binary(bytes) => {
                if bytes.len() % 2 != 0 || samples.len() + bytes.len() / 2 > 960000 {
                    return Err("invalid PCM input".into());
                }
                samples.extend(
                    bytes
                        .chunks_exact(2)
                        .map(|p| i16::from_le_bytes([p[0], p[1]])),
                );
                if !echo {
                    continue;
                }
            }
            Message::Text(t) if t == "interrupt" => {
                samples.clear();
                continue;
            }
            Message::Text(t) if t == "turn_end" => {}
            Message::Close(_) => {
                ws.flush().await?;
                break;
            }
            Message::Ping(_) | Message::Pong(_) => continue,
            _ => return Err("unexpected command".into()),
        }
        if samples.is_empty() {
            ws.send(Message::text("error: empty turn")).await?;
            continue;
        }
        let clip = AudioFrame::mono(std::mem::take(&mut samples), 16000);
        input.send(Frame::InputAudio(Arc::new(clip)))?;
        let out = rx.recv().await.ok_or("pipeline stopped")?;
        let start = tokio::time::Instant::now();
        let mut written = 0;
        let packets_per_second = if streaming { 50 } else { 25 };
        let samples_per_packet = out.sample_rate as usize / packets_per_second;
        for part in out.pcm.chunks(samples_per_packet) {
            let data: Vec<u8> = part.iter().flat_map(|s| s.to_le_bytes()).collect();
            ws.send(Message::binary(data)).await?;
            written += part.len();
            tokio::time::sleep_until(
                start + Duration::from_secs_f64(written as f64 / out.sample_rate as f64),
            )
            .await;
        }
        if !echo {
            ws.send(Message::text("turn_done")).await?;
        }
    }
    input.send(Frame::End { reason: None })?;
    worker.await??;
    Ok(())
}
