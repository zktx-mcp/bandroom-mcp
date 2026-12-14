// The studio's audio worklet: the worklet side of spessasynth_lib 4.4.13 (its src/worklet_processor.ts and
// src/synthesizer/worklet/worklet_synthesizer_core.ts, as its processor's source map gives them) written as plain
// JavaScript over the vendored engine files, unchanged. So the sound comes from the same spessasynth_core file the
// server's engine run loads, not from a copy bundled into a processor. engine.js loads it (a worklet takes no import
// map, so the loader points these import names at the files the page's import map names).
import { BasicMIDI, SoundBankLoader, SpessaLog, SpessaSynthCoreUtils } from "spessasynth_core";
import { BasicSynthesizerCore, DEFAULT_SEQUENCER_OPTIONS } from "spessasynth_lib";

// src/utils/other.ts
const ConsoleColors = SpessaSynthCoreUtils.ConsoleColors;
// src/utils/fill_with_defaults.ts
const fillWithDefaults = (obj, defObj) => ({ ...defObj, ...obj });
// src/synthesizer/basic/synth_config.ts
const VISUAL_CHANNEL_OUTPUTS_START = 2;
// src/synthesizer/worklet/worklet_processor_name.ts
const WORKLET_PROCESSOR_NAME = "spessasynth-worklet-processor";

class WorkletSynthesizerCore extends BasicSynthesizerCore {
    port;
    channelOutputs = null; // the channels' outputs among those process() is handed, made once

    constructor(synthCoreConfig, port) {
        super(synthCoreConfig, (data, transfer) => {
            port.postMessage(data, transfer);
        });
        this.port = port;
        void this.synthesizer.ready.then(() => {
            this.port.onmessage = (e) => this.handleMessage(e.data);
            this.postReady("sf3Decoder", null);
        });
    }

    process(_inputs, outputs) {
        if (this.destroyed) {
            return false;
        }
        this.startBlock();
        const channelOutputs = (this.channelOutputs ??= new Array(outputs.length - VISUAL_CHANNEL_OUTPUTS_START));
        for (let i = 0; i < channelOutputs.length; i++)
            channelOutputs[i] = outputs[i + VISUAL_CHANNEL_OUTPUTS_START];
        this.synthesizer.process(outputs[0][0], outputs[0][1], undefined, undefined, this.channelOutputs);
        this.reverbCapture?.moveCapturedData(outputs[1][0], outputs[1][1], 0, outputs[1][0].length);
        this.finishBlock();
        return true;
    }

    handleMessage(m) {
        if (m.type === "startOfflineRender") {
            this.startOfflineRender(m.data);
            return;
        }
        super.handleMessage(m);
    }

    startOfflineRender(config) {
        if (this.sequencers.length === 0) this.createNewSequencer();
        const sq = this.sequencers[0];
        for (const [i, b] of config.soundBankList.entries()) {
            try {
                this.synthesizer.soundBankManager.addSoundBank(
                    SoundBankLoader.fromArrayBuffer(b.soundBankBuffer),
                    `bank-${i}`,
                    b.bankOffset
                );
            } catch (error) {
                this.post({ type: "soundBankError", data: error, currentTime: this.synthesizer.currentTime });
            }
        }
        if (config.snapshot !== undefined) {
            this.synthesizer.applySnapshot(config.snapshot);
        }
        SpessaLog.info("%cStarting to render the audio data!", ConsoleColors.info);
        sq.loopCount = config.loopCount;
        this.synthesizer.setSystemParameter("autoAllocateVoices", true);
        this.synthesizer.setSystemParameter("eventsEnabled", true);
        const seqOptions = fillWithDefaults(config.sequencerOptions, DEFAULT_SEQUENCER_OPTIONS);
        sq.skipToFirstNoteOn = seqOptions.skipToFirstNoteOn;
        sq.playbackRate = seqOptions.initialPlaybackRate;
        try {
            sq.loadNewSongList([BasicMIDI.copyFrom(config.midiSequence)]);
            sq.play();
        } catch (error) {
            this.handleSequencerError(0, error, false);
        }
        this.postReady("startOfflineRender", null);
    }
}

class WorkletSynthesizerProcessor extends AudioWorkletProcessor {
    core;

    constructor(options) {
        super();
        this.core = new WorkletSynthesizerCore(
            { ...options.processorOptions, sampleRate, initialTime: currentTime },
            this.port
        );
    }

    process(inputs, outputs) {
        return this.core.process(inputs, outputs);
    }
}

registerProcessor(WORKLET_PROCESSOR_NAME, WorkletSynthesizerProcessor);
SpessaLog.info("%cProcessor successfully registered!", ConsoleColors.recognized);
