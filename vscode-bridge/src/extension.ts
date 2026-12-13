import * as vscode from 'vscode';
import * as net from 'node:net';
import * as path from 'node:path';
import * as fs from 'node:fs/promises';
import { createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { homedir } from 'node:os';
import { BridgeError, Editor, object } from './editor';

const limit = 512 * 1024;
let listener: Listener | undefined;
let starting = false;
let resumeFile: string | undefined;

function runtime() {
    return process.env.SIERRA_VSCODE_HOME || path.join(homedir(), '.sierra-vscode');
}

function signature(key: Buffer, text: string): string {
    return createHmac('sha256', key).update(text).digest('hex');
}

function signed(key: Buffer, input: unknown, text: string): boolean {
    return typeof input === 'string' && /^[a-f0-9]{64}$/.test(input)
        && timingSafeEqual(Buffer.from(input, 'hex'), Buffer.from(signature(key, text), 'hex'));
}

async function privateFile(file: string) {
    const entry = await fs.lstat(file);
    if (!entry.isFile() || entry.nlink !== 1 || entry.uid !== process.getuid?.() || (entry.mode & 0o077)
        || entry.size > 32_768) {
        throw new BridgeError('configuration', 'Bridge state must be private and owned by your account.');
    }
    return object(JSON.parse(await fs.readFile(file, 'utf8')));
}

function publicError(error: unknown) {
    if (error instanceof BridgeError) { return { code: error.code, message: error.message }; }
    const code = (error as NodeJS.ErrnoException)?.code;
    if (code === 'ENOENT') { return { code: 'missing', message: 'The requested project file is unavailable.' }; }
    if (code === 'EEXIST') { return { code: 'exists', message: 'The destination already exists.' }; }
    return { code: 'failed', message: 'VS Code could not complete the operation.' };
}

class Listener {
    private readonly key = randomBytes(32);
    private readonly editor: Editor;
    private readonly name = `bridge-${randomBytes(6).toString('hex')}.sock`;
    private readonly endpoint: string;
    private readonly lease: string;
    private readonly sockets = new Set<net.Socket>();
    private readonly server = net.createServer(socket => this.connection(socket));
    private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left);
    private idle?: NodeJS.Timeout;
    private active = false;
    private expires = 0;
    private closed = false;
    private published = false;

    constructor(private readonly directory: string, private readonly root: string) {
        this.editor = new Editor(root);
        this.endpoint = path.join(directory, this.name);
        this.lease = path.join(directory, 'session.json');
        this.status.text = '$(plug) Sierra Bridge';
        this.status.tooltip = 'Local Sierra bridge is available for this project. Click to disconnect.';
        this.status.command = 'sierraBridge.stop';
    }

    async start(until?: number) {
        if (Buffer.byteLength(this.endpoint) >= 104) {
            throw new BridgeError('configuration', 'Use a shorter private bridge directory.');
        }
        const existing = await privateFile(this.lease).catch((error: NodeJS.ErrnoException) => {
            if (error.code !== 'ENOENT') { throw error; }
            return undefined;
        });
        if (existing) {
            if (typeof existing.pid !== 'number' || !Number.isInteger(existing.pid) || existing.pid < 1) {
                throw new BridgeError('configuration', 'The previous bridge lease is invalid.');
            }
            try {
                process.kill(existing.pid, 0);
                throw new BridgeError('busy', 'A VS Code window already owns the bridge.');
            } catch (error) {
                if ((error as NodeJS.ErrnoException).code !== 'ESRCH') { throw error; }
            }
            // The prior extension host is gone. Only remove its private, named artifacts.
            if (typeof existing.socket === 'string' && /^bridge-[a-f0-9]{12}\.sock$/.test(existing.socket)) {
                const prior = path.join(this.directory, existing.socket);
                const entry = await fs.lstat(prior).catch(() => undefined);
                if (entry?.isSocket() && entry.uid === process.getuid?.()) { await fs.unlink(prior); }
            }
            await fs.unlink(this.lease);
        }
        await new Promise<void>((resolve, reject) => {
            this.server.once('error', reject);
            this.server.listen(this.endpoint, () => {
                this.server.off('error', reject);
                resolve();
            });
        });
        this.server.on('error', () => { void this.stop(); });
        await fs.chmod(this.endpoint, 0o600);
        await fs.writeFile(this.lease, JSON.stringify({ root: this.root, pid: process.pid, socket: this.name,
            key: this.key.toString('hex') }), { mode: 0o600, flag: 'wx' });
        this.published = true;
        if (until !== undefined && until <= Date.now()) {
            throw new BridgeError('expired', 'The previous session expired.');
        }
        this.status.show();
        console.info('Sierra bridge listening on private Unix socket.');
        this.resetIdle(until);
    }

    private resetIdle(until?: number) {
        clearTimeout(this.idle);
        if (!this.closed && !this.active) {
            const seconds = vscode.workspace.getConfiguration('sierraBridge').get('idleSeconds', 120);
            const ms = Math.min(Math.min(3600, Math.max(5, seconds)) * 1000,
                until === undefined ? Infinity : until - Date.now());
            this.expires = Date.now() + ms;
            this.idle = setTimeout(() => {
                console.info('Sierra bridge idle timeout.');
                void this.stop();
            }, ms);
            this.idle.unref();
        }
    }

    private connection(socket: net.Socket) {
        if (this.sockets.size >= 8 || this.closed) { socket.destroy(); return; }
        this.sockets.add(socket);
        const abort = new AbortController();
        let buffer = Buffer.alloc(0);
        let nonce: string | undefined;
        let submitted = false;
        socket.setTimeout(2500, () => socket.destroy());
        socket.on('error', () => socket.destroy());
        socket.once('close', () => { abort.abort(); this.sockets.delete(socket); });
        socket.on('data', data => {
            if (submitted || buffer.length + data.length > limit) { socket.destroy(); return; }
            buffer = Buffer.concat([buffer, data]);
            const newline = buffer.indexOf(10);
            if (newline < 0) { return; }
            if (newline !== buffer.length - 1) { socket.destroy(); return; }
            try {
                const value: unknown = JSON.parse(buffer.subarray(0, newline).toString('utf8'));
                buffer = Buffer.alloc(0);
                if (!nonce) {
                    const { challenge } = object(value, ['challenge']);
                    if (typeof challenge !== 'string' || !/^[a-f0-9]{32}$/.test(challenge)) {
                        socket.destroy();
                        return;
                    }
                    nonce = randomBytes(16).toString('hex');
                    socket.write(JSON.stringify({ proof: signature(this.key, `server:${challenge}`), nonce }) + '\n');
                    return;
                }
                const { body, auth } = object(value, ['body', 'auth']);
                if (typeof body !== 'string' || !signed(this.key, auth, nonce + body)) {
                    socket.destroy();
                    return;
                }
                submitted = true;
                const { id, operation, args } = object(JSON.parse(body), ['id', 'operation', 'args']);
                if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || typeof operation !== 'string') {
                    socket.destroy();
                    return;
                }
                const seconds = ['move_file', 'rollback'].includes(operation) ? 45 : 7;
                socket.setTimeout(seconds * 1000);
                void this.dispatch(socket, abort.signal, id, operation, args);
            } catch {
                socket.destroy();
            }
        });
    }

    private async dispatch(socket: net.Socket, signal: AbortSignal, id: string, operation: string, args: unknown) {
        if (this.active) {
            socket.end(JSON.stringify({ id, error: { code: 'busy', message: 'Another editor request is active.' } }) + '\n');
            return;
        }
        this.active = true;
        this.resetIdle();
        let response: string;
        let close = false;
        try {
            const config = await privateFile(path.join(this.directory, 'workspace.json'));
            if (config.root !== this.root || await fs.realpath(this.root) !== this.root) {
                throw new BridgeError('workspace', 'The authorized project changed.');
            }
            const result = await this.editor.run(operation, args, signal);
            close = operation === 'disconnect';
            response = JSON.stringify({ id, result });
            if (Buffer.byteLength(response) >= limit - 1) {
                throw new BridgeError('response_size', 'Request a smaller result.');
            }
        } catch (error) {
            response = JSON.stringify({ id, error: publicError(error) });
        } finally {
            this.active = false;
            this.resetIdle();
        }
        socket.end(response + '\n', () => { if (close) { void this.stop(); } });
    }

    async stop(reloading = false) {
        if (this.closed) { return; }
        this.closed = true;
        clearTimeout(this.idle);
        this.status.dispose();
        this.server.close();
        for (const socket of this.sockets) { socket.destroy(); }
        if (this.published) {
            // Only a clean host shutdown can hand off a still-active session.
            // Explicit stop, disconnect and idle expiry never trigger a restart.
            const current = await privateFile(this.lease).catch(() => undefined);
            if (current?.socket === this.name) {
                await fs.unlink(this.lease).catch(() => undefined);
                if (reloading && resumeFile && this.expires > Date.now()) {
                    const handoff = { root: this.root, until: Math.min(this.expires, Date.now() + 30000) };
                    await fs.writeFile(resumeFile, JSON.stringify(handoff), {mode: 0o600, flag: 'wx'})
                        .catch(() => console.warn('Sierra bridge reload handoff unavailable.'));
                }
            }
        }
        if (listener === this) { listener = undefined; }
    }
}

async function start(resume?: {root: string; until: number}): Promise<boolean> {
    if (listener) { return true; }
    if (starting) { return false; }
    starting = true;
    let candidate: Listener | undefined;
    try {
        const folders = vscode.workspace.workspaceFolders;
        if (!vscode.workspace.isTrusted || !folders?.length || folders.some(f => f.uri.scheme !== 'file')
            || vscode.env.remoteName) {
            throw new BridgeError('trust', 'Open one trusted local project folder to start the Sierra bridge.');
        }
        const dir = runtime();
        const info = await fs.lstat(dir);
        if (await fs.realpath(dir) !== dir || !info.isDirectory() || info.uid !== process.getuid?.() || (info.mode & 0o077)) {
            throw new BridgeError('configuration', 'The Sierra bridge directory must be canonical and account-private.');
        }
        const config = await privateFile(path.join(dir, 'workspace.json'));
        if (resume && config.root !== resume.root) { return false; }
        const folder = folders.find(f => f.uri.fsPath === config.root)?.uri.fsPath;
        if (!folder) {
            throw new BridgeError('workspace',
                `Wrong VS Code window. Run Sierra: Start Development Bridge in the window for ${config.root}.`);
        }
        if (await fs.realpath(folder) !== folder) {
            throw new BridgeError('workspace', 'Open the canonical project folder in VS Code.');
        }
        if (config.root !== folder || folder === homedir() || folder === path.parse(folder).root) {
            throw new BridgeError('workspace', 'Authorize this exact project from the Sierra VS Code CLI first.');
        }
        candidate = new Listener(dir, folder);
        await candidate.start(resume?.until);
        listener = candidate;
        return true;
    } catch (error) {
        await candidate?.stop();
        const reason = publicError(error);
        console.warn(`Sierra bridge start rejected (${reason.code}).`);
        void vscode.window.showErrorMessage(`Sierra: ${reason.message}`);
        return false;
    } finally {
        starting = false;
    }
}

export async function activate(context: vscode.ExtensionContext) {
    context.subscriptions.push(vscode.commands.registerCommand('sierraBridge.start', () => start()),
        vscode.commands.registerCommand('sierraBridge.stop', () => listener?.stop()),
        vscode.workspace.onDidChangeWorkspaceFolders(() => { void listener?.stop(); }));
    if (!context.storageUri || context.storageUri.scheme !== 'file' || vscode.env.remoteName) { return; }
    const id = createHash('sha256').update(context.storageUri.fsPath).digest('hex').slice(0, 24);
    resumeFile = path.join(runtime(), `reload-${id}.json`);
    const resume = await privateFile(resumeFile).catch(() => undefined);
    if (!resume) { return; }
    const dir = await fs.lstat(runtime());
    if (!dir.isDirectory() || dir.uid !== process.getuid?.() || (dir.mode & 0o077)
        || await fs.realpath(runtime()) !== runtime()) { return; }
    await fs.unlink(resumeFile);
    if (typeof resume.root === 'string' && typeof resume.until === 'number'
        && resume.until > Date.now() && resume.until <= Date.now() + 30000
        && vscode.workspace.isTrusted && vscode.workspace.workspaceFolders?.some(f => f.uri.fsPath === resume.root)) {
        await start({root: resume.root, until: resume.until});
    }
}

export async function deactivate() {
    await listener?.stop(true);
}
