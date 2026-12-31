// Bundle only for interoperability tests. The playground has no npm dependencies.
import { PipecatClient, RTVIEvent } from "@pipecat-ai/client-js";
import { SmallWebRTCTransport, WavMediaManager } from "@pipecat-ai/small-webrtc-transport";

window.events = [];
window.client = new PipecatClient({
  transport: new SmallWebRTCTransport({ iceServers: [], mediaManager: new WavMediaManager() }),
  enableMic: true,
  enableCam: false,
});
for (const key of ["BotReady", "UserStartedSpeaking", "UserStoppedSpeaking",
  "UserTranscript", "BotLlmText", "BotStartedSpeaking", "BotStoppedSpeaking",
  "ServerMessage", "Metrics", "Error"]) {
  client.on(RTVIEvent[key], data => window.events.push([key, data]));
}
client.on(RTVIEvent.TrackStarted, (track, participant) => {
  if (track.kind === "audio" && !participant?.local)
    window.events.push(["RemoteAudio", track.readyState]);
});
