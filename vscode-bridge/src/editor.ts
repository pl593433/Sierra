import * as vscode from 'vscode';
import * as fs from 'node:fs/promises';
import { constants } from 'node:fs';
import * as path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';

type RecordValue = Record<string, unknown>;
type LocatedEdit = { range: vscode.Range; text: string };
type Document = { doc: vscode.TextDocument; path: string; revision: string; disk: string };
type Checkpoint = { relative: string; before: string; after: string; version: number; disk: string };
const fileLimit = 128 * 1024;
const ignored = new Set(['.git', '.venv', 'node_modules', '__pycache__', '.sierra', '.codex', '.agents']);
const privateName = /^(?:\.(?:env(?:[.-].*)?|git|aws|ssh|gnupg|npmrc|netrc|pypirc|sierra.*)|(?:id_rsa|id_ed25519|credentials?|secrets?|api[-_]?keys?|tokens?)(?:[._-].*)?|.*\.(?:pem|key|p12|pfx|kdbx|jks|keystore|sqlite3?|db))$/i;

export class BridgeError extends Error {
    constructor(readonly code: string, message: string) { super(message); }
}

export function object(input: unknown, keys?: readonly string[]): RecordValue {
    if (!input || typeof input !== 'object' || Array.isArray(input) ||
        (keys && Object.keys(input).some(key => !keys.includes(key)))) {
        throw new BridgeError('request', 'Unexpected request fields.');
    }
    return input as RecordValue;
}

function str(value: unknown, maximum = 1024): string {
    if (typeof value !== 'string' || value.length > maximum) {
        throw new BridgeError('request', 'Expected a string within the supported length.');
    }
    return value;
}

function integer(value: unknown, minimum = 0, maximum = 2 ** 31 - 1): number {
    if (typeof value !== 'number' || !Number.isInteger(value) || value < minimum || value > maximum) {
        throw new BridgeError('request', 'Expected an integer within the supported range.');
    }
    return value;
}

function hash(input: string | Uint8Array): string {
    return createHash('sha256').update(input).digest('hex');
}

function point(document: vscode.TextDocument, input: unknown): vscode.Position {
    if (!Array.isArray(input) || input.length !== 2) {
        throw new BridgeError('range', 'Use a zero-based [line, UTF-16 column] pair.');
    }
    const line = integer(input[0], 0, document.lineCount - 1);
    const column = integer(input[1], 0, document.lineAt(line).text.length);
    const text = document.lineAt(line).text;
    if (column && column < text.length && /[\uD800-\uDBFF]/.test(text[column - 1])
        && /[\uDC00-\uDFFF]/.test(text[column])) {
        throw new BridgeError('range', 'An edit cannot split a Unicode surrogate pair.');
    }
    return new vscode.Position(line, column);
}

const fields: Record<string, readonly string[]> = {
    status: [], disconnect: [], active_editor: ['selection'], open_file: ['path', 'position'],
    read_file: ['path', 'start_line', 'end_line'], create_file: ['path', 'text'],
    create_directory: ['path'], move_file: ['path', 'destination'],
    apply_edit: ['changes'], preview_diff: ['changes'], save_file: ['path', 'version', 'revision'],
    rollback: ['checkpoint'], diagnostics: ['path', 'severity', 'delta'],
    definition: ['path', 'position'], references: ['path', 'position'], hover: ['path', 'position'],
    workspace_symbols: ['query'], extensions: [], debug: ['action', 'thread', 'path', 'line'],
    rename: ['path', 'position', 'version', 'revision', 'name'],
    symbols: ['path'], code_actions: ['path', 'position'],
    quick_fix: ['path', 'position', 'version', 'revision', 'title'],
    format: ['path', 'version', 'revision'], organize_imports: ['path', 'version', 'revision'],
};
export const operations = Object.keys(fields);

export class Editor {
    private checkpoints = new Map<string, Checkpoint[]>();
    private lastDiagnostics = new Map<string, Map<string, object>>();

    constructor(readonly root: string) {}

    private async local(relative: unknown, allowMissing = false): Promise<string> {
        const parts = str(relative).split('/');
        let current = this.root;
        for (const [index, part] of parts.entries()) {
            if (!part || part === '.' || part === '..' || /[\\:\x00-\x1F]/.test(part)
                || ignored.has(part.toLowerCase()) || privateName.test(part)) {
                throw new BridgeError('path', 'Use a permitted relative project path.');
            }
            current = path.join(current, part);
            const entry = await fs.lstat(current).catch((error: NodeJS.ErrnoException) => {
                if (allowMissing && index === parts.length - 1 && error.code === 'ENOENT') { return; }
                throw error;
            });
            if (entry?.isSymbolicLink() || (entry?.isFile() && entry.nlink !== 1)
                || (entry && !entry.isFile() && !entry.isDirectory())) {
                throw new BridgeError('path', 'Linked or special project paths are unavailable.');
            }
        }
        return current;
    }

    private assertWritable(relative: string) {
        const parts = relative.toLowerCase().split('/');
        if (parts.includes('.vscode') || parts.some(part => part.endsWith('.code-workspace'))) {
            throw new BridgeError('path', 'Edit VS Code automation and workspace settings manually.');
        }
    }

    private async relative(uri: vscode.Uri): Promise<string> {
        const relative = path.relative(this.root, uri.fsPath);
        if (uri.scheme !== 'file' || await this.local(relative) !== uri.fsPath) {
            throw new BridgeError('path', 'This file is outside the authorized project.');
        }
        return relative;
    }

    private async disk(target: string): Promise<Buffer> {
        const file = await fs.open(target, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
        try {
            const info = await file.stat();
            if (!info.isFile() || info.nlink !== 1 || info.size > fileLimit) {
                throw new BridgeError('file_size', 'Only regular files up to 128 KiB are supported.');
            }
            const bytes = Buffer.alloc(info.size + 1);
            const { bytesRead } = await file.read(bytes, 0, bytes.length, 0);
            if (bytesRead !== info.size) {
                throw new BridgeError('conflict', 'The file changed while it was being read.');
            }
            const content = bytes.subarray(0, bytesRead);
            try {
                if (content.includes(0)) { throw new Error(); }
                new TextDecoder('utf-8', { fatal: true }).decode(content);
            } catch {
                throw new BridgeError('encoding', 'Only UTF-8 text files are supported.');
            }
            return content;
        } finally {
            await file.close();
        }
    }

    private async document(relative: unknown): Promise<Document> {
        const target = await this.local(relative);
        const bytes = await this.disk(target);
        if (await fs.realpath(target) !== target) {
            throw new BridgeError('path', 'Use the canonical project-relative filename.');
        }
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(target));
        const text = doc.getText();
        if (!doc.isDirty && new TextDecoder('utf-8').decode(bytes) !== text) {
            throw new BridgeError('conflict', 'The editor buffer differs from the UTF-8 file on disk.');
        }
        if (/-----BEGIN [^-\r\n]*PRIVATE KEY-----/i.test(text)) {
            throw new BridgeError('private_file', 'This document contains private-key material.');
        }
        if (Buffer.byteLength(text) > fileLimit) {
            throw new BridgeError('file_size', 'The editor buffer exceeds the size limit.');
        }
        const disk = hash(bytes);
        return { doc, path: str(relative), disk, revision: hash(disk + doc.getText()) };
    }

    private verify(item: Document, args: RecordValue, allowOwned = false) {
        const { doc, disk, revision } = item;
        if (doc.version !== integer(args.version, 1) || revision !== str(args.revision, 64)) {
            throw new BridgeError('conflict', 'The document version or revision changed. Read it again.');
        }
        if (!doc.isDirty) {
            return;
        }
        const owned = allowOwned && [...this.checkpoints.values()].some(entries => entries.some(entry =>
            entry.relative === item.path && entry.version === doc.version && entry.disk === disk
            && entry.after === doc.getText()));
        if (!owned) {
            throw new BridgeError('dirty', 'Save or review your unsaved editor changes before continuing.');
        }
    }

    private assertActive(signal: AbortSignal) {
        if (signal.aborted) { throw new BridgeError('cancelled', 'The request was cancelled.'); }
        if (!vscode.workspace.isTrusted || !vscode.workspace.workspaceFolders?.some(
            folder => folder.uri.scheme === 'file' && folder.uri.fsPath === this.root)) {
            throw new BridgeError('trust', 'The trusted local workspace changed.');
        }
    }

    private async apply(documents: { item: Document; args: RecordValue; edits: LocatedEdit[] }[],
                        preview: boolean, signal: AbortSignal) {
        const workspaceEdit = new vscode.WorkspaceEdit();
        const entries: Checkpoint[] = [];
        for (const { item, args, edits } of documents) {
            this.assertWritable(item.path);
            this.verify(item, args);
            const before = item.doc.getText();
            let after = before;
            let previous = before.length + 1;
            for (const { range, text } of [...edits].sort((a, b) => b.range.start.compareTo(a.range.start))) {
                const start = item.doc.offsetAt(range.start);
                const end = item.doc.offsetAt(range.end);
                if (end > previous || start === previous) {
                    throw new BridgeError('range', 'Edits must not overlap or share a start position.');
                }
                const eol = item.doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n';
                const normalized = text.replace(/\r\n|\r|\n/g, eol);
                after = after.slice(0, start) + normalized + after.slice(end);
                workspaceEdit.replace(item.doc.uri, range, normalized);
                previous = start;
            }
            if (Buffer.byteLength(after) > fileLimit) {
                throw new BridgeError('file_size', 'The result exceeds the file size limit.');
            }
            entries.push({ relative: item.path, before, after, version: item.doc.version, disk: item.disk });
        }
        const changed = entries.filter(entry => entry.before !== entry.after);
        if (preview) {
            let budget = 20_000;
            return { files: changed.map(entry => {
                let first = 0;
                while (first < entry.before.length && first < entry.after.length &&
                       entry.before[first] === entry.after[first]) { first++; }
                let endBefore = entry.before.length;
                let endAfter = entry.after.length;
                while (endBefore > first && endAfter > first &&
                       entry.before[endBefore - 1] === entry.after[endAfter - 1]) { endBefore--; endAfter--; }
                const packed = { path: entry.relative, offset: first,
                    removed: entry.before.slice(first, Math.min(endBefore, first + budget / 2)),
                    added: entry.after.slice(first, Math.min(endAfter, first + budget / 2)),
                    truncated: endBefore - first > budget / 2 || endAfter - first > budget / 2 };
                budget -= packed.removed.length + packed.added.length;
                return packed;
            }) };
        }
        if (!changed.length) { return { files: [], checkpoint: null }; }
        // Check the disk again after all documents are loaded, then check editor versions synchronously.
        for (const { item } of documents) {
            if (hash(await this.disk(await this.local(item.path))) !== item.disk) {
                throw new BridgeError('conflict', 'A file changed on disk. Read it again.');
            }
        }
        this.assertActive(signal);
        for (const { item, args } of documents) { this.verify(item, args); }
        if (!await vscode.workspace.applyEdit(workspaceEdit)) {
            throw new BridgeError('conflict', 'VS Code rejected the workspace edit.');
        }
        const checkpoint = randomUUID();
        for (const entry of changed) {
            const item = documents.find(value => value.item.path === entry.relative)!.item;
            if (item.doc.getText() !== entry.after) {
                throw new BridgeError('conflict', 'The buffer changed during the edit. Review it in VS Code.');
            }
            entry.version = item.doc.version;
        }
        this.checkpoints.set(checkpoint, changed);
        if (this.checkpoints.size > 8) { this.checkpoints.delete(this.checkpoints.keys().next().value!); }
        return { files: changed.map(entry => ({ path: entry.relative, version: entry.version })), checkpoint };
    }

    private async changes(args: RecordValue, preview: boolean, signal: AbortSignal) {
        if (!Array.isArray(args.changes) || !args.changes.length || args.changes.length > 8) {
            throw new BridgeError('request', 'Supply edits for one to eight files.');
        }
        const seen = new Set<string>();
        const documents = [];
        for (const raw of args.changes) {
            const change = object(raw, ['path', 'version', 'revision', 'edits']);
            const item = await this.document(change.path);
            if (seen.has(item.doc.uri.fsPath) || !Array.isArray(change.edits)
                || !change.edits.length || change.edits.length > 64) {
                throw new BridgeError('request', 'Supply a unique file and one to 64 edits per file.');
            }
            seen.add(item.doc.uri.fsPath);
            const edits = change.edits.map(rawEdit => {
                const edit = object(rawEdit, ['start', 'end', 'text']);
                const start = point(item.doc, edit.start);
                const end = point(item.doc, edit.end);
                if (end.isBefore(start)) { throw new BridgeError('range', 'The end precedes the start.'); }
                return { range: new vscode.Range(start, end), text: str(edit.text, fileLimit) };
            });
            documents.push({ item, args: change, edits });
        }
        return this.apply(documents, preview, signal);
    }

    private async rollback(args: RecordValue, signal: AbortSignal) {
        const identifier = str(args.checkpoint);
        const entries = this.checkpoints.get(identifier);
        if (!entries) { throw new BridgeError('checkpoint', 'The checkpoint is unavailable.'); }
        const approved = await vscode.window.showWarningMessage(
            `Revert Sierra's changes in ${entries.length} file(s)?`, { modal: true }, 'Revert Sierra changes');
        this.assertActive(signal);
        if (!approved) { throw new BridgeError('cancelled', 'Rollback was cancelled.'); }
        const docs = await Promise.all(entries.map(entry => this.document(entry.relative)));
        const edit = new vscode.WorkspaceEdit();
        for (const [index, entry] of entries.entries()) {
            const item = docs[index];
            if (item.doc.version !== entry.version || item.doc.getText() !== entry.after || item.disk !== entry.disk) {
                throw new BridgeError('conflict', 'A file changed after Sierra edited it. Review the changes manually.');
            }
            edit.replace(item.doc.uri, new vscode.Range(item.doc.positionAt(0),
                item.doc.positionAt(entry.after.length)), entry.before);
        }
        this.assertActive(signal);
        if (!await vscode.workspace.applyEdit(edit)) {
            throw new BridgeError('conflict', 'VS Code rejected the rollback.');
        }
        this.checkpoints.delete(identifier);
        return { restored: entries.map(entry => entry.relative), save_in_editor: true };
    }

    private async diagnostics(args: RecordValue) {
        const target = args.path === undefined ? undefined : await this.local(args.path);
        const severity = args.severity === undefined ? undefined : integer(args.severity, 0, 3);
        if (args.delta !== undefined && typeof args.delta !== 'boolean') {
            throw new BridgeError('request', 'The diagnostics delta flag must be a boolean.');
        }
        const snapshot = new Map<string, object>();
        let truncated = false;
        for (const [uri, rows] of vscode.languages.getDiagnostics()) {
            if (target && uri.fsPath !== target) { continue; }
            const relative = await this.relative(uri).catch(() => undefined);
            if (!relative) { continue; }
            for (const row of rows) {
                if (severity !== undefined && row.severity !== severity) { continue; }
                if (snapshot.size >= 100) { truncated = true; break; }
                const value = { path: relative, severity: row.severity, source: row.source,
                    message: row.message.slice(0, 512), line: row.range.start.line, column: row.range.start.character };
                snapshot.set(JSON.stringify(value), value);
            }
            if (truncated) { break; }
        }
        if (!args.delta) { return { diagnostics: [...snapshot.values()], truncated }; }
        const key = JSON.stringify([target, severity]);
        const previous = this.lastDiagnostics.get(key) ?? new Map<string, object>();
        if (!truncated) {
            this.lastDiagnostics.set(key, snapshot);
            if (this.lastDiagnostics.size > 8) {
                this.lastDiagnostics.delete(this.lastDiagnostics.keys().next().value!);
            }
        }
        return { added: [...snapshot].filter(([id]) => !previous.has(id)).map(([, value]) => value),
            resolved: truncated ? [] : [...previous].filter(([id]) => !snapshot.has(id)).map(([, value]) => value),
            truncated };
    }

    private async provider(operation: string, args: RecordValue, signal: AbortSignal) {
        const item = await this.document(args.path);
        const { doc } = item;
        const execute = vscode.commands.executeCommand;
        const position = args.position === undefined ? undefined : point(doc, args.position);
        if (['definition', 'references', 'rename', 'hover', 'code_actions', 'quick_fix'].includes(operation) && !position) {
            throw new BridgeError('request', 'A document position is required.');
        }
        if (operation === 'definition' || operation === 'references') {
            const command = operation === 'definition' ? 'vscode.executeDefinitionProvider' : 'vscode.executeReferenceProvider';
            const rows = await execute<(vscode.Location | vscode.LocationLink)[]>(command, doc.uri, position);
            const locations = [];
            for (const row of (rows ?? []).slice(0, 80)) {
                const uri = 'targetUri' in row ? row.targetUri : row.uri;
                const range = 'targetUri' in row ? row.targetSelectionRange ?? row.targetRange : row.range;
                const relative = await this.relative(uri).catch(() => undefined);
                if (relative) { locations.push({ path: relative, line: range.start.line, column: range.start.character }); }
            }
            return { locations, empty: !rows?.length };
        }
        if (operation === 'hover') {
            const rows = await execute<vscode.Hover[]>('vscode.executeHoverProvider', doc.uri, position);
            return { hover: (rows ?? []).slice(0, 8).flatMap(row => row.contents.slice(0, 3).map(content =>
                (typeof content === 'string' ? content : content.value).slice(0, 512))) };
        }
        if (operation === 'symbols') {
            const rows = await execute<(vscode.SymbolInformation | vscode.DocumentSymbol)[]>(
                'vscode.executeDocumentSymbolProvider', doc.uri);
            const symbols: object[] = [];
            const visit = (rows: (vscode.SymbolInformation | vscode.DocumentSymbol)[], depth: number) => {
                for (const row of rows) {
                    if (symbols.length === 80) { return; }
                    const range = 'selectionRange' in row ? row.selectionRange : row.location.range;
                    symbols.push({ name: row.name.slice(0, 200), kind: row.kind, line: range.start.line });
                    if (depth < 6 && 'children' in row) { visit(row.children, depth + 1); }
                }
            };
            visit(rows ?? [], 0);
            return { symbols };
        }
        if (operation !== 'code_actions') { this.verify(item, args); }
        const checkedVersion = doc.version;
        let edits: vscode.TextEdit[] | undefined;
        if (operation === 'rename') {
            const name = str(args.name, 100);
            if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) {
                throw new BridgeError('request', 'Use a simple identifier.');
            }
            const result = await execute<vscode.WorkspaceEdit>('vscode.executeDocumentRenameProvider',
                doc.uri, position, name);
            if (!result || result.entries().length !== 1 || !result.has(doc.uri)) {
                throw new BridgeError('scope', 'Only single-document provider renames are supported.');
            }
            edits = result.get(doc.uri);
        } else if (operation === 'format') {
            const config = vscode.workspace.getConfiguration('editor', doc.uri);
            edits = await execute<vscode.TextEdit[]>('vscode.executeFormatDocumentProvider', doc.uri,
                { tabSize: config.get('tabSize', 4), insertSpaces: config.get('insertSpaces', true) });
        } else {
            const range = position ? new vscode.Range(position, position) :
                new vscode.Range(doc.positionAt(0), doc.positionAt(doc.getText().length));
            const kind = operation === 'organize_imports' ? 'source.organizeImports' :
                operation === 'quick_fix' ? 'quickfix' : undefined;
            const rows = await execute<(vscode.CodeAction | vscode.Command)[]>(
                'vscode.executeCodeActionProvider', doc.uri, range, kind, 12);
            if (operation === 'code_actions') {
                return { actions: (rows ?? []).slice(0, 40).map(value => ({ title: value.title.slice(0, 200),
                    kind: 'kind' in value ? value.kind?.value : undefined,
                    editable: 'edit' in value && !!value.edit && !value.command &&
                        value.edit.entries().every(([uri]) => uri.toString() === doc.uri.toString()) })) };
            }
            const title = operation === 'quick_fix' ? str(args.title) : undefined;
            const actions = (rows ?? []).filter((value): value is vscode.CodeAction =>
                'edit' in value && !!value.edit && !value.command && !value.disabled && (!title || value.title === title));
            if (actions.length !== 1 || actions[0].edit!.entries().length !== 1
                || !actions[0].edit!.has(doc.uri)) {
                throw new BridgeError('unavailable', 'A unique text-only action for this document is unavailable.');
            }
            edits = actions[0].edit!.get(doc.uri);
        }
        if (checkedVersion !== doc.version) {
            throw new BridgeError('conflict', 'The document changed while the provider was working.');
        }
        if (!edits?.length) { return { files: [], message: 'The provider returned no edits.' }; }
        if (edits.length > 128 || edits.some(edit => !edit.range.isEqual(doc.validateRange(edit.range)))) {
            throw new BridgeError('range', 'Provider edits exceed supported ranges or counts.');
        }
        return this.apply([{ item, args, edits: edits.map(edit => ({ range: edit.range, text: edit.newText })) }],
            false, signal);
    }

    private async debug(args: RecordValue, signal: AbortSignal) {
        const session = vscode.debug.activeDebugSession;
        const action = str(args.action, 24);
        if (!session || session.workspaceFolder?.uri.fsPath !== this.root ||
                session.workspaceFolder.uri.scheme !== 'file') {
            throw new BridgeError('scope', 'Start and select a debugger in the authorized folder first.');
        }
        if (action === 'status') { return { type: session.type }; }
        const controls = ['pause', 'continue', 'stepIn', 'stepOut', 'next'];
        if (![...controls, 'threads', 'stackTrace', 'breakpoint', 'stop'].includes(action)) {
            throw new BridgeError('request', 'Unsupported debugger action.');
        }
        const choice = await vscode.window.showWarningMessage(
            `Allow Sierra to run ${action} on the selected ${session.type} debugger?`, {modal: true}, 'Allow once');
        this.assertActive(signal);
        if (choice !== 'Allow once' || session !== vscode.debug.activeDebugSession) {
            throw new BridgeError('cancelled', 'Debugger action cancelled.');
        }
        if (action === 'stop') { await vscode.debug.stopDebugging(session); return { stopped: true }; }
        if (action === 'breakpoint') {
            const { doc } = await this.document(args.path);
            const line = integer(args.line, 0, doc.lineCount - 1);
            this.assertActive(signal);
            vscode.debug.addBreakpoints([new vscode.SourceBreakpoint(
                new vscode.Location(doc.uri, new vscode.Position(line, 0)))]);
            return { line };
        }
        const threadId = action === 'threads' ? undefined : integer(args.thread);
        const result = await session.customRequest(action, {threadId, levels: 24});
        if (action === 'threads') {
            return { ids: result.threads.slice(0, 64).map((t: {id: number}) => integer(t.id)) };
        }
        if (action === 'stackTrace') {
            const frames = [];
            for (const frame of result.stackFrames.slice(0, 24)) {
                if (typeof frame.source?.path !== 'string') { continue; }
                const file = await this.relative(vscode.Uri.file(frame.source.path)).catch(() => undefined);
                if (file) { frames.push({ path: file, line: integer(frame.line), id: integer(frame.id) }); }
            }
            return { frames };
        }
        return { accepted: action };
    }

    async run(operation: string, raw: unknown, signal: AbortSignal): Promise<unknown> {
        if (!operations.includes(operation)) { throw new BridgeError('operation', 'Unsupported editor operation.'); }
        const args = object(raw, fields[operation]);
        this.assertActive(signal);
        switch (operation) {
            case 'status': return { connected: true, root: this.root, trusted: true, capabilities: operations };
            case 'workspace_symbols': {
                const rows = await vscode.commands.executeCommand<vscode.SymbolInformation[]>(
                    'vscode.executeWorkspaceSymbolProvider', str(args.query, 100));
                const symbols = [];
                for (const row of (rows ?? []).slice(0, 100)) {
                    const file = await this.relative(row.location.uri).catch(() => undefined);
                    if (file) {
                        symbols.push({ path: file, name: row.name.slice(0, 120), line: row.location.range.start.line });
                    }
                }
                return { symbols };
            }
            case 'extensions': return { installed: vscode.extensions.all.slice(0, 300).map(ext => ({
                id: ext.id, active: ext.isActive, version: ext.packageJSON.version,
                debugTypes: Array.isArray(ext.packageJSON.contributes?.debuggers)
                    ? ext.packageJSON.contributes.debuggers.slice(0, 20).map((d: {type: string}) => d.type) : []
            })) };
            case 'debug': return this.debug(args, signal);
            case 'disconnect': return { connected: false };
            case 'apply_edit':
            case 'preview_diff': return this.changes(args, operation === 'preview_diff', signal);
            case 'rollback': return this.rollback(args, signal);
            case 'diagnostics': return this.diagnostics(args);
            case 'active_editor': {
                const editor = vscode.window.activeTextEditor;
                if (!editor) { return { active: null }; }
                if (args.selection !== undefined && typeof args.selection !== 'boolean') {
                    throw new BridgeError('request', 'The selection flag must be a boolean.');
                }
                const relative = await this.relative(editor.document.uri);
                const item = await this.document(relative);
                return { path: relative, version: item.doc.version, revision: item.revision,
                    dirty: item.doc.isDirty, language: item.doc.languageId,
                    ...(args.selection === true ? { selection: {
                        start: [editor.selection.start.line, editor.selection.start.character],
                        end: [editor.selection.end.line, editor.selection.end.character],
                    } } : {}) };
            }
            case 'create_directory':
            case 'create_file': {
                const target = await this.local(args.path, true);
                this.assertWritable(str(args.path));
                this.assertActive(signal);
                if (operation === 'create_directory') {
                    await fs.mkdir(target);
                } else {
                    const content = str(args.text ?? '', fileLimit);
                    if (Buffer.byteLength(content) > fileLimit || content.includes('\0')) {
                        throw new BridgeError('file_size', 'Supply UTF-8 text within the file size limit.');
                    }
                    await fs.writeFile(target, content, { flag: 'wx' });
                }
                return { created: args.path };
            }
            case 'move_file': {
                this.assertWritable(str(args.path));
                this.assertWritable(str(args.destination));
                const approved = await vscode.window.showWarningMessage('Allow Sierra to move this project file?',
                    { modal: true, detail: `${str(args.path)} → ${str(args.destination)}` }, 'Move file');
                if (!approved) { throw new BridgeError('cancelled', 'The move was cancelled.'); }
                const item = await this.document(args.path);
                const target = await this.local(args.destination, true);
                if (item.doc.isDirty) { throw new BridgeError('dirty', 'The file has unsaved changes.'); }
                this.assertActive(signal);
                const edit = new vscode.WorkspaceEdit();
                edit.renameFile(item.doc.uri, vscode.Uri.file(target), { overwrite: false, ignoreIfExists: false });
                if (!await vscode.workspace.applyEdit(edit)) { throw new BridgeError('conflict', 'The move failed.'); }
                return { moved: args.destination };
            }
            case 'open_file':
            case 'read_file':
            case 'save_file': {
                const item = await this.document(args.path);
                const { doc } = item;
                if (operation === 'open_file') {
                    const position = args.position === undefined ? undefined : point(doc, args.position);
                    this.assertActive(signal);
                    await vscode.window.showTextDocument(doc, { preserveFocus: true,
                        selection: position && new vscode.Range(position, position) });
                    return { opened: item.path, version: doc.version, revision: item.revision, dirty: doc.isDirty };
                }
                if (operation === 'save_file') {
                    this.assertWritable(item.path);
                    this.assertActive(signal);
                    this.verify(item, args, true);
                    if (doc.isDirty && !await doc.save()) {
                        throw new BridgeError('save', 'VS Code could not save the document.');
                    }
                    const disk = hash(await this.disk(await this.local(item.path)));
                    for (const entries of this.checkpoints.values()) {
                        for (const entry of entries) {
                            if (entry.relative === item.path && entry.disk === item.disk && entry.after === doc.getText()
                                && entry.version === doc.version) { entry.disk = disk; }
                        }
                    }
                    return { saved: item.path, version: doc.version, revision: hash(disk + doc.getText()) };
                }
                const start = integer(args.start_line ?? 0, 0, doc.lineCount - 1);
                const end = integer(args.end_line ?? Math.min(start + 199, doc.lineCount - 1), start,
                    Math.min(start + 499, doc.lineCount - 1));
                const text = doc.getText(new vscode.Range(start, 0, end, doc.lineAt(end).text.length));
                return { path: item.path, version: doc.version, revision: item.revision, dirty: doc.isDirty,
                    language: doc.languageId, line_count: doc.lineCount, text: text.slice(0, 24_000),
                    truncated: text.length > 24_000 || end < doc.lineCount - 1, start_line: start, end_line: end };
            }
            default: return this.provider(operation, args, signal);
        }
    }
}
