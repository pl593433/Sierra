const assert = require('node:assert/strict');
const { mkdtemp, readFile, realpath, rm, writeFile } = require('node:fs/promises');
const Module = require('node:module');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

class Position {
    constructor(line, character) { this.line = line; this.character = character; }
    compareTo(other) { return this.line - other.line || this.character - other.character; }
    isBefore(other) { return this.compareTo(other) < 0; }
}

class Range {
    constructor(start, end) { this.start = start; this.end = end; }
}

class WorkspaceEdit {
    edits = [];
    replace(uri, range, text) { this.edits.push({ uri, range, text }); }
}

const uri = fsPath => ({ scheme: 'file', fsPath });
const docs = new Map();
const workspace = {
    isTrusted: true,
    async openTextDocument(target) {
        if (!docs.has(target.fsPath)) {
            const doc = {
                uri: target, text: await readFile(target.fsPath, 'utf8'), version: 1, isDirty: false, eol: 1,
                languageId: 'plaintext', get lineCount() { return 1; },
                lineAt() { return { text: this.text }; },
                offsetAt(position) { return position.character; },
                positionAt(offset) { return new Position(0, offset); },
                getText(range) { return range ? this.text.slice(range.start.character, range.end.character) : this.text; },
            };
            docs.set(target.fsPath, doc);
        }
        return docs.get(target.fsPath);
    },
    async applyEdit(edits) {
        for (const edit of edits.edits) {
            const doc = await this.openTextDocument(edit.uri);
            doc.text = doc.text.slice(0, edit.range.start.character) + edit.text +
                doc.text.slice(edit.range.end.character);
            doc.version++;
            doc.isDirty = true;
        }
        return true;
    },
    getConfiguration() { return { get: (_field, fallback) => fallback }; },
};
const fake = {
    debug: {}, workspace, Position, Range, WorkspaceEdit, Uri: { file: uri }, EndOfLine: { CRLF: 2 },
    window: { showWarningMessage: async () => 'Revert Sierra changes' },
    commands: { executeCommand: async () => undefined },
};
const originalLoad = Module._load;
Module._load = function (name, ...rest) { return name === 'vscode' ? fake : originalLoad.call(this, name, ...rest); };
const { Editor } = require('../out/editor.js');
Module._load = originalLoad;

test('mock VS Code APIs preserve unrelated changes and reject stale rollback', async () => {
    const root = await realpath(await mkdtemp(path.join(os.tmpdir(), 'sierra-edit-test-')));
    try {
        workspace.workspaceFolders = [{ uri: uri(root) }];
        await writeFile(path.join(root, 'tracked.txt'), 'hello');
        await writeFile(path.join(root, 'user.txt'), 'user changes');
        const editor = new Editor(root);
        const invoke = (name, args) => editor.run(name, args, new AbortController().signal);
        const edit = async text => {
            const snapshot = await invoke('read_file', { path: 'tracked.txt' });
            return invoke('apply_edit', { changes: [{ path: 'tracked.txt', version: snapshot.version,
                revision: snapshot.revision, edits: [{ start: [0, 0], end: [0, 5], text }] }] });
        };
        const saved = await edit('world');
        const reverted = await invoke('rollback', { checkpoint: saved.checkpoint });
        assert.deepEqual(reverted.restored, ['tracked.txt']);
        assert.equal((await invoke('read_file', { path: 'tracked.txt' })).text, 'hello');
        assert.equal(await readFile(path.join(root, 'user.txt'), 'utf8'), 'user changes');

        const buffer = docs.get(path.join(root, 'tracked.txt'));
        buffer.isDirty = false;
        const second = await edit('world');
        buffer.text = 'user edited tracked';
        buffer.version++;
        await assert.rejects(invoke('rollback', { checkpoint: second.checkpoint }), { code: 'conflict' });
        assert.equal(buffer.text, 'user edited tracked');
    } finally {
        await rm(root, { recursive: true, force: true });
    }
});

test('mock VS Code API reports unavailable formatting and enforces workspace trust', async () => {
    const root = await realpath(await mkdtemp(path.join(os.tmpdir(), 'sierra-provider-test-')));
    try {
        workspace.workspaceFolders = [{ uri: uri(root) }];
        await writeFile(path.join(root, 'file.txt'), 'plain text');
        const editor = new Editor(root);
        const signal = new AbortController().signal;
        const read = await editor.run('read_file', { path: 'file.txt' }, signal);
        const format = await editor.run('format', { path: 'file.txt', version: read.version, revision: read.revision }, signal);
        assert.equal(format.message, 'The provider returned no edits.');
        workspace.isTrusted = false;
        await assert.rejects(editor.run('status', {}, signal), { code: 'trust' });
    } finally {
        workspace.isTrusted = true;
        await rm(root, { recursive: true, force: true });
    }
});

test('multi-folder symbols and debugging stay inside the approved local root', async () => {
    const root = await realpath(await mkdtemp(path.join(os.tmpdir(), 'sierra-dap-test-')));
    const other = { uri: uri(path.dirname(root)) };
    const local = { uri: uri(root) };
    const original = fake.window.showWarningMessage;
    try {
        workspace.workspaceFolders = [other, local];
        const editor = new Editor(root);
        const invoke = (name, args) => editor.run(name, args, new AbortController().signal);
        const file = path.join(root, 'demo.js');
        await writeFile(file, 'const x = 0;');
        fake.commands.executeCommand = async () => [file, __filename].map(p => ({
            name: 'x', location: { uri: uri(p), range: {start: {line: 0}} }
        }));
        assert.deepEqual((await invoke('workspace_symbols', {query: 'x'})).symbols,
            [{name: 'x', path: 'demo.js', line: 0}]);
        const requests = [];
        fake.debug = {activeDebugSession: {workspaceFolder: other, type: 'mock',
            customRequest: async action => {
                requests.push(action);
                if (action === 'threads') { return {threads: [{id: 7, name: 'sensitive'}]}; }
                return {stackFrames: [{source: {path: file}, id: 1, line: 2, name: 'sensitive'}]};
            }}};
        await assert.rejects(invoke('debug', {action: 'threads'}), {code: 'scope'});
        fake.debug.activeDebugSession.workspaceFolder = local;
        await assert.rejects(invoke('debug', {action: 'threads'}), {code: 'cancelled'});
        fake.window.showWarningMessage = async () => 'Allow once';
        await assert.rejects(invoke('debug', {action: 'evaluate'}), {code: 'request'});
        assert.deepEqual(await invoke('debug', {action: 'threads'}), {ids: [7]});
        assert.deepEqual(await invoke('debug', {action: 'stackTrace', thread: 7}),
            {frames: [{path: 'demo.js', id: 1, line: 2}]});
        await invoke('debug', {action: 'next', thread: 7});
        assert.deepEqual(requests, ['threads', 'stackTrace', 'next']);
    } finally {
        fake.commands.executeCommand = async () => undefined;
        fake.window.showWarningMessage = original;
        delete fake.debug;
        await rm(root, {recursive: true, force: true});
    }
});
