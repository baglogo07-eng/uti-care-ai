// DOM and request identifiers from the active, server-authorized screening.
const workflow = document.getElementById("voice-workflow");
const startButton = document.getElementById("start-button");
const stopButton = document.getElementById("stop-button");
const voiceStatus = document.getElementById("voice-status");
const backLink = document.getElementById("voice-back");
const reviewLink = document.getElementById("review-saved-interview");
const finishPrompt = document.getElementById("voice-finish-prompt");
const headers = {"X-CSRF-Token": workflow.dataset.csrf, "X-Screening-Id": workflow.dataset.encounter};
let activeCall = null;

/**
 * Release audio and WebRTC resources for the active call and restore navigation.
 * @param {Object} call Active interview state.
 * @returns {void}
 */
function closeCall(call) {
    if (activeCall !== call) return;
    activeCall = null;
    clearTimeout(call.startupTimeout);
    delete workflow.dataset.voicePhase;
    call.welcomeAudio?.pause();
    call.stream?.getTracks().forEach(track => track.stop());
    call.peer?.close();
    if (call.audio) call.audio.srcObject = null;
    startButton.disabled = false;
    stopButton.disabled = true;
    backLink.hidden = false;
    if (reviewLink) reviewLink.hidden = false;
}

/**
 * Exit a failed handshake or greeting and let the patient retry.
 * @param {Object} call Interview state that encountered the error.
 * @returns {void}
 */
function failStartup(call) {
    if (activeCall !== call) return;
    closeCall(call);
    voiceStatus.textContent = "Unable to start the voice interview. Select Start or Resume Interview to try again.";
}

/**
 * Enable the muted audio track and Finish control after the opening audio drains.
 * @param {Object} call Active interview state.
 * @returns {void}
 */
function enableInterviewInput(call) {
    if (activeCall !== call || call.inputReady) return;
    clearTimeout(call.startupTimeout);
    delete workflow.dataset.voicePhase;
    voiceStatus.textContent = "Ready. You can speak now.";
    call.inputReady = true;
    call.stream.getAudioTracks().forEach(track => { track.enabled = true; });
    stopButton.disabled = false;
}

/**
 * Submit a finalized transcript item and track its write until the server replies.
 * @param {Object} call Interview state tracking pending writes and saved answers.
 * @param {Object} data Provider item ID, content index, and transcript text.
 * @param {"user"|"assistant"} role Message author recorded with the transcript.
 * @returns {Promise<void>}
 */
async function saveTranscript(call, data, role) {
    const messageId = data.item_id && `${data.item_id}:${data.content_index ?? 0}`;
    if (!messageId || !data.transcript?.trim()) return;

    /** @returns {Promise<void>} Save one item with CSRF and encounter headers. */
    const pending = (async () => {
        try {
            const response = await fetch("/save-voice-message", {
                method: "POST",
                headers: {...headers, "Content-Type": "application/json"},
                body: JSON.stringify({message_id: messageId, role, content: data.transcript})
            });
            if (!response.ok) throw new Error();
            if (role === "user") {
                call.savedAnswer = true;
                workflow.dataset.resuming = "true";
            }
        } catch {
            call.failed = true;
            voiceStatus.textContent = "Some interview information could not be saved.";
        }
    })();
    call.saves.add(pending);
    await pending;
    call.saves.delete(pending);
}

/**
 * Process Realtime events for the current call, including startup, speaking
 * indicators, transcript writes, and the outstanding work needed for submission.
 * @param {Object} call Interview state associated with the data channel.
 * @param {MessageEvent} rawEvent JSON message from Realtime.
 * @returns {void}
 */
function handleEvent(call, rawEvent) {
    if (activeCall !== call) return;
    const data = JSON.parse(rawEvent.data);
    call.lastEvent = performance.now();
    // Wait for session.created before seeding the welcome or requesting one resumed turn.
    if (!call.inputReady) {
        if (data.type === "session.created" && !call.startupSent) {
            call.startupSent = true;
            if (call.welcome) {
                // Keep the item ID short and stable so reconnects can deduplicate the saved greeting.
                call.welcomeId = "item_u_screen_welcome";
                call.channel.send(JSON.stringify({type: "conversation.item.create", item: {
                    id: call.welcomeId, type: "message", role: "assistant",
                    content: [{type: "output_text", text: call.welcome.text}]
                }}));
            } else {
                call.channel.send(JSON.stringify({type: "response.create"}));
            }
        } else if (data.type === "conversation.item.added" && data.item?.id === call.welcomeId &&
                   call.welcomeId && !call.welcomePlaying) {
            call.welcomePlaying = true;
            workflow.dataset.voicePhase = "speaking";
            voiceStatus.textContent = "Voice assistant speaking. Your microphone is muted.";
            call.welcomeAudio.play().catch(() => failStartup(call));
        } else if (!call.welcome && data.type === "output_audio_buffer.started") {
            workflow.dataset.voicePhase = "speaking";
            voiceStatus.textContent = "Voice assistant speaking. Your microphone is muted.";
        } else if (!call.welcome && data.type === "output_audio_buffer.stopped") {
            enableInterviewInput(call);
        } else if (data.type === "error" ||
                   (!call.welcome && data.type === "response.done" && data.response.status !== "completed")) {
            failStartup(call);
            return;
        }
    }
    if (!stopButton.disabled) {
        if (data.type === "input_audio_buffer.speech_started") {
            workflow.dataset.voicePhase = "listening";
            voiceStatus.textContent = "Listening…";
        } else if (data.type === "output_audio_buffer.started") {
            workflow.dataset.voicePhase = "speaking";
            voiceStatus.textContent = "Voice assistant speaking…";
        } else if ((data.type === "input_audio_buffer.speech_stopped" && workflow.dataset.voicePhase === "listening") ||
                   (data.type === "output_audio_buffer.stopped" && workflow.dataset.voicePhase === "speaking")) {
            delete workflow.dataset.voicePhase;
            voiceStatus.textContent = "Microphone connected. Interview active.";
        }
    }
    if (data.type === "input_audio_buffer.speech_started" || data.type === "input_audio_buffer.committed") {
        if (call.inputReady && !call.transcribed.has(data.item_id)) call.awaitingTranscripts.add(data.item_id);
    }
    if (data.type === "conversation.item.input_audio_transcription.completed" ||
        data.type === "conversation.item.input_audio_transcription.failed") {
        if (!call.inputReady) return;
        call.transcribed.add(data.item_id);
        call.awaitingTranscripts.delete(data.item_id);
        if (data.type.endsWith(".failed")) call.failed = true;
        else void saveTranscript(call, data, "user");
    }
    if (data.type === "response.output_audio_transcript.done" ||
        data.type === "response.output_audio_transcription.done") {
        void saveTranscript(call, data, "assistant");
        if (/\bclick\s+finish interview and continue\b/i.test(data.transcript || "")) finishPrompt.hidden = false;
    }
    if (data.type === "response.created") call.responses.add(data.response.id);
    if (data.type === "response.done") call.responses.delete(data.response.id);
}

/**
 * Open a WebRTC call with a short-lived credential and attach a muted microphone.
 * @returns {Promise<void>}
 */
startButton.addEventListener("click", async () => {
    if (activeCall) return;
    const call = {saves: new Set(), awaitingTranscripts: new Set(), transcribed: new Set(),
        responses: new Set(), failed: false, savedAnswer: false, lastEvent: performance.now()};
    activeCall = call;
    finishPrompt.hidden = true;
    startButton.disabled = true;
    backLink.hidden = true;
    if (reviewLink) reviewLink.hidden = true;
    voiceStatus.textContent = "Connecting to voice assistant…";
    workflow.dataset.voicePhase = "connecting";
    try {
        const tokenResponse = await fetch("/voice-session", {method: "POST", headers});
        if (!tokenResponse.ok) throw new Error();
        const token = await tokenResponse.json();
        const key = token.value || token.client_secret?.value;
        if (!key) throw new Error();
        call.welcome = token.welcome;
        if (call.welcome) {
            call.welcomeAudio = new Audio(call.welcome.audio_url);
            call.welcomeAudio.preload = "auto";
            /** @returns {void} Save the prepared greeting and unlock input after playback. */
            call.welcomeAudio.addEventListener("ended", () => {
                if (activeCall !== call) return;
                void saveTranscript(call, {item_id: call.welcomeId, transcript: call.welcome.text}, "assistant");
                enableInterviewInput(call);
            }, {once: true});
            /** @returns {void} Treat an unreadable welcome asset as a startup failure. */
            call.welcomeAudio.addEventListener("error", () => failStartup(call), {once: true});
        }

        call.stream = await navigator.mediaDevices.getUserMedia({audio: true});
        if (activeCall !== call) {
            call.stream.getTracks().forEach(track => track.stop());
            return;
        }
        call.stream.getAudioTracks().forEach(track => { track.enabled = false; });
        call.peer = new RTCPeerConnection();
        call.audio = document.createElement("audio");
        call.audio.autoplay = true;
        /**
         * Attach incoming assistant audio to the local player.
         * @param {RTCTrackEvent} event Remote audio-track notification.
         * @returns {void}
         */
        call.peer.ontrack = (event) => { call.audio.srcObject = event.streams[0]; };
        for (const track of call.stream.getTracks()) call.peer.addTrack(track, call.stream);

        const channel = call.channel = call.peer.createDataChannel("oai-events");
        call.startupTimeout = setTimeout(() => failStartup(call), 25000);
        channel.addEventListener("message", (event) => handleEvent(call, event));
        /** @returns {void} Release local resources when the data channel closes. */
        channel.addEventListener("close", () => {
            if (activeCall !== call) return;
            closeCall(call);
            voiceStatus.textContent = "The connection ended. Start again to resume your saved interview.";
        });

        const offer = await call.peer.createOffer();
        await call.peer.setLocalDescription(offer);
        const sdp = await fetch("https://api.openai.com/v1/realtime/calls", {
            method: "POST",
            headers: {"Authorization": `Bearer ${key}`, "Content-Type": "application/sdp"},
            body: offer.sdp
        });
        if (!sdp.ok) throw new Error();
        await call.peer.setRemoteDescription({type: "answer", sdp: await sdp.text()});
    } catch {
        failStartup(call);
    }
});

/**
 * Stop sending speech, wait for pending responses and writes, then open submission
 * if a patient answer is on record. Incomplete saves keep the interview resumable.
 * @returns {Promise<void>}
 */
stopButton.addEventListener("click", async () => {
    const call = activeCall;
    if (!call) return;
    stopButton.disabled = true;
    voiceStatus.textContent = "Saving the last interview answers…";
    workflow.dataset.voicePhase = "saving";
    call.stream.getAudioTracks().forEach(track => { track.enabled = false; });

    // Send silence while committed turns and transcript saves finish.
    const started = performance.now();
    let saved = false;
    while (activeCall === call && !call.failed && performance.now() - started < 12000) {
        const now = performance.now();
        if (now - Math.max(started, call.lastEvent) >= 1000 &&
            !call.awaitingTranscripts.size && !call.responses.size && !call.saves.size) {
            saved = true;
            break;
        }
        await new Promise(resolve => setTimeout(resolve, 100));
    }
    if (activeCall !== call) return;
    closeCall(call);
    if (!saved) {
        voiceStatus.textContent = "The last answer didn’t finish saving. Resume the interview and try again.";
        return;
    }
    if (call.savedAnswer || workflow.dataset.resuming === "true") {
        window.location.assign(workflow.dataset.submission);
    } else {
        voiceStatus.textContent = "Answer at least one interview question before continuing.";
    }
});
