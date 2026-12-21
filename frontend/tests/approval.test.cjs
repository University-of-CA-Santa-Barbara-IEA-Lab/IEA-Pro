const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const Module = require("node:module");
const { test } = require("node:test");
const ts = require("typescript");
const realtime = require("@openai/agents/realtime");

// Exercise the real session emitter without connecting or sending an email.
class OfflineSession extends realtime.RealtimeSession {
  constructor(...args) {
    super(...args);
    this.sent = [];
    this.decisions = [];
    this.transport.sendEvent = event => this.sent.push(event);
  }
  async connect() {}
  async approve(item) { this.decisions.push({ item, approved: true }); }
  async reject(item) { this.decisions.push({ item, approved: false }); }
}

function loadAgent() {
  const filename = path.resolve(__dirname, "../lib/agent.ts");
  const compiled = ts.transpileModule(readFileSync(filename, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const originalRequire = loaded.require.bind(loaded);
  loaded.require = (name) => {
    if (name === "@openai/agents/realtime") return { ...realtime, RealtimeSession: OfflineSession };
    if (name === "./api") return { api: async () => ({ context: "", value: "offline" }) };
    if (name === "./voice-history") {
      const helperFile = path.resolve(__dirname, "../lib/voice-history.ts");
      const helper = new Module(helperFile, loaded);
      helper._compile(ts.transpileModule(readFileSync(helperFile, "utf8"), {
        compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
      }).outputText, helperFile);
      return helper.exports;
    }
    if (name === "./workspace-story") {
      const helperFile = path.resolve(__dirname, "../lib/workspace-story.ts");
      const helper = new Module(helperFile, loaded);
      helper._compile(ts.transpileModule(readFileSync(helperFile, "utf8"), {
        compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
      }).outputText, helperFile);
      return helper.exports;
    }
    return originalRequire(name);
  };
  loaded._compile(compiled.outputText, filename);
  return loaded.exports;
}

test("approval events preserve the SDK item and email details", async () => {
  const approvals = [];
  const session = await loadAgent().createVoiceSession({
    workspaceId: "test", sessionId: "test", onCanvas() {}, onBack() {},
    getScreenContext() {}, onStatus() {},
    onApprovalRequested: (approval) => approvals.push(approval),
  });
  for (const [name, summary] of [
    ["send_gmail_message", "Send this Gmail message"],
    ["create_gmail_draft", "Create this Gmail draft"],
    ["send_gmail_draft", "Send this Gmail draft"],
    ["create_calendar_event", "Create this Calendar event and notify guests"],
    ["call_mcp_action", "Allow call_mcp_action to change external state"],
  ]) {
    const approvalItem = { toolName: name, rawItem: {
      type: "function_call", name, callId: name, arguments: '{"to":"test@example.com"}',
    } };
    session.emit("tool_approval_requested", {}, {}, { type: "function_approval", approvalItem });
    const approval = approvals.at(-1);
    assert.equal(approval.approvalItem, approvalItem);
    assert.equal(approval.id, name);
    assert.equal(approval.toolName, name);
    assert.equal(approval.summary, summary);
    assert.equal(approval.arguments, approvalItem.rawItem.arguments);
  }
});

async function setup() {
  const resolved = [];
  const canvases = [];
  const session = await loadAgent().createVoiceSession({
    workspaceId: "test", sessionId: "test", onCanvas: view => canvases.push(view), onBack() {},
    getScreenContext() {}, onStatus() {}, onApprovalResolved: id => resolved.push(id),
  });
  // Connection now seeds screen context; assertions below concern approval events.
  session.sent.length = 0;
  const emit = event => session.transport.emit("*", event);
  function stage(id = "email", toolName = "send_gmail_message") {
    const approvalItem = { toolName, rawItem: { type: "function_call", name: toolName, callId: id,
      arguments: JSON.stringify({ to: "alex@example.com", subject: "Hello", body: "The reviewed message." }) } };
    session.emit("tool_approval_requested", {}, {}, { type: "function_approval", approvalItem });
    return approvalItem;
  }
  function questionDone(id = "email") {
    const response = { id: `question-${id}`, status: "completed", metadata: { voice_approval_id: id }, output: [] };
    emit({ type: "response.created", response });
    emit({ type: "response.done", response });
  }
  function say(transcript, item_id = "speech") {
    emit({ type: "input_audio_buffer.speech_started", item_id });
    emit({ type: "conversation.item.input_audio_transcription.completed", item_id, transcript });
  }
  return { session, emit, stage, questionDone, say, resolved, canvases };
}

for (const answer of ["yes", "Send it.", "Yes, please!", "go ahead", "no", "Don't send it."]) {
  test(`spoken ${answer} resolves the exact staged SDK item once`, async () => {
    const t = await setup();
    const item = t.stage();
    assert.equal(t.session.sent.filter(e => e.type === "response.create").length, 1);
    assert.equal(t.canvases.at(-1).components[0].body, "The reviewed message.");
    t.questionDone();
    t.say(answer);
    t.say(answer, "duplicate");
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(t.session.decisions, [{ item, approved: !/^(no|don't)/i.test(answer) }]);
    assert.deepEqual(t.resolved, ["email"]);
  });
}

test("old speech, unrelated responses, and pre-question yes cannot approve", async () => {
  const t = await setup();
  t.emit({ type: "input_audio_buffer.speech_started", item_id: "old" });
  t.stage();
  t.say("yes", "early");
  t.emit({ type: "response.done", response: { id: "other", status: "completed", output: [] } });
  t.say("yes", "unrelated");
  t.questionDone();
  t.emit({ type: "conversation.item.input_audio_transcription.completed", item_id: "old", transcript: "yes" });
  assert.equal(t.session.decisions.length, 0);
});

test("revision retires the pending message and later yes cannot send it", async () => {
  const t = await setup();
  const item = t.stage(); t.questionDone();
  t.say("Yes, but change the subject first");
  await new Promise(resolve => setImmediate(resolve));
  t.say("yes", "later");
  assert.deepEqual(t.session.decisions, [{ item, approved: false }]);
});

test("click and speech share one resolution guard", async () => {
  const t = await setup(); const item = t.stage(); t.questionDone();
  const click = t.session.resolveApproval("email", true);
  t.say("yes"); await click;
  assert.deepEqual(t.session.decisions, [{ item, approved: true }]);
});

test("multiple pending actions and non-email actions cannot take a bare yes", async () => {
  const t = await setup(); t.stage(); t.questionDone(); t.stage("second"); t.say("yes");
  assert.equal(t.session.decisions.length, 0);
  const other = await setup(); other.stage("external", "call_mcp_action"); other.questionDone("external"); other.say("yes");
  assert.equal(other.session.decisions.length, 0);
});

test("calendar approval renders exact event details and accepts schedule it", async () => {
  const t = await setup();
  const approvalItem = { toolName: "create_calendar_event", rawItem: {
    type: "function_call", name: "create_calendar_event", callId: "calendar",
    arguments: JSON.stringify({
      summary: "Yield review", start: "2026-09-22T12:00:00-05:00", end: "2026-09-22T13:00:00-05:00",
      timezone: "America/Chicago", attendees: ["annika@example.com"], description: "Review evidence",
      location: "San Antonio, TX", calendar_id: "primary", create_google_meet: false,
    }),
  } };
  t.session.emit("tool_approval_requested", {}, {}, { type: "function_approval", approvalItem });
  assert.equal(t.canvases.at(-1).title, "Calendar event");
  assert.match(t.canvases.at(-1).components[0].rows[0][1], /2026-09-22/);
  t.questionDone("calendar");
  t.say("schedule it");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(t.session.decisions, [{ item: approvalItem, approved: true }]);
});

test("confirmation waits for the active response to finish", async () => {
  const t = await setup();
  t.emit({ type: "response.created", response: { id: "working", output: [] } });
  t.stage(); assert.equal(t.session.sent.length, 0);
  t.emit({ type: "response.done", response: { id: "working", status: "completed", output: [] } });
  assert.equal(t.session.sent.filter(e => e.type === "response.create").length, 1);
});


test("voice errors expose nested messages and codes instead of object coercion", () => {
  const { voiceErrorMessage } = loadAgent();
  assert.equal(voiceErrorMessage({ error: { message: "Invalid item ID", code: "invalid_value" } }), "Invalid item ID (invalid_value)");
  assert.equal(voiceErrorMessage(new Error("Microphone unavailable")), "Microphone unavailable");
  assert.equal(voiceErrorMessage("Connection closed"), "Connection closed");
  const circular = {}; circular.error = circular;
  assert.match(voiceErrorMessage(circular), /unknown voice error/);
});
