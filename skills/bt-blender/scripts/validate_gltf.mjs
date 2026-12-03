#!/usr/bin/env node
/**
 * validate_gltf: runs the Khronos glTF-Validator on a .glb or .gltf and prints one JSON result line.
 *
 *   node validate_gltf.mjs <file.glb|file.gltf> [--validator-dir <dir>] [--max-issues 100] [--ignore CODE ...]
 *
 * The validator is an npm package, not bundled with the skill. It is looked for in --validator-dir, then
 * $BT_GLTF_VALIDATOR_DIR, then node_modules beside this script, then the global npm folder. Install it once:
 *   npm install --prefix <bt-blender>/scripts gltf-validator
 * When it is not installed the result says skipped (with that command) and the exit code is 0, so a
 * machine without it is not reported as a broken asset.
 *
 * Exit code: 0 valid (or skipped), 1 the validator found errors or the file could not be read, 2 bad options.
 *
 * Portions adapted from colinurbs/game-asset-modeling (tools/khronos_validate.mjs)
 * -- Copyright (c) 2026 Colin Urban, MIT License:
 *
 *   Permission is hereby granted, free of charge, to any person obtaining a copy
 *   of this software and associated documentation files (the "Software"), to deal
 *   in the Software without restriction, including without limitation the rights
 *   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *   copies of the Software, and to permit persons to whom the Software is
 *   furnished to do so, subject to the following conditions:
 *
 *   The above copyright notice and this permission notice shall be included in all
 *   copies or substantial portions of the Software.
 *
 *   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 *   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 *   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 *   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 *   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 *   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 *   SOFTWARE.
 *
 * Changes: validator discovery with a skipped result, a summary instead of the raw report, a non-zero
 * exit on errors, and option handling.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

/** Folder holding this script; `npm install --prefix` here puts the validator in its node_modules. */
const SCRIPT_DIRECTORY = path.dirname(fileURLToPath(import.meta.url));

/** npm package name of the Khronos validator. */
const VALIDATOR_PACKAGE = 'gltf-validator';

/** Environment variable naming a folder that holds the validator. */
const VALIDATOR_DIRECTORY_VARIABLE = 'BT_GLTF_VALIDATOR_DIR';

/** Issue codes ignored by default: unused objects are common in exporter output and harmless. */
const DEFAULT_IGNORED_ISSUES = ['UNUSED_OBJECT'];

/** Default cap on the issues the validator reports. */
const DEFAULT_MAX_ISSUES = 100;

/** Validator severity numbers. */
const SEVERITY_NAMES = ['error', 'warning', 'info', 'hint'];

/** Exit codes, shared with the bt-blender tools. */
const EXIT_PASSED = 0;
const EXIT_FAILED = 1;
const EXIT_BAD_OPTIONS = 2;

/** The install command reported when the validator is missing. */
const INSTALL_HINT = `npm install --prefix "${SCRIPT_DIRECTORY}" ${VALIDATOR_PACKAGE}`;

/**
 * Prints the single result line.
 * @param {object} result - The result.
 */
function emit(result) {
    process.stdout.write(`${JSON.stringify({ tool: 'validate-gltf', ...result })}\n`);
}

/**
 * Parses the command line.
 * @param {string[]} argv - Arguments after the script name.
 * @returns {{ file: string, validatorDirectory: string | undefined, maxIssues: number, ignored: string[] }}
 * @throws {Error} On a missing file argument or a bad value.
 */
function parseArguments(argv) {
    const options = { file: undefined, validatorDirectory: undefined, maxIssues: DEFAULT_MAX_ISSUES, ignored: [...DEFAULT_IGNORED_ISSUES] };
    for (let index = 0; index < argv.length; index += 1) {
        const argument = argv[index];
        if (argument === '--validator-dir') {
            options.validatorDirectory = argv[++index];
        } else if (argument === '--max-issues') {
            options.maxIssues = Number.parseInt(argv[++index], 10);
            if (!Number.isInteger(options.maxIssues) || options.maxIssues < 1) throw new Error('--max-issues needs a positive integer');
        } else if (argument === '--ignore') {
            while (index + 1 < argv.length && !argv[index + 1].startsWith('--')) options.ignored.push(argv[++index]);
        } else if (argument.startsWith('--')) {
            throw new Error(`unknown option ${argument}`);
        } else if (options.file) {
            throw new Error(`only one file can be validated (got ${options.file} and ${argument})`);
        } else {
            options.file = argument;
        }
    }
    if (!options.file) throw new Error('usage: validate_gltf.mjs <file.glb|file.gltf> [--validator-dir <dir>]');
    return options;
}

/**
 * The global npm package folder, or undefined when npm is not available.
 * @returns {string | undefined} Folder path.
 */
function globalNodeModules() {
    const probe = spawnSync('npm', ['root', '-g'], { encoding: 'utf8', shell: process.platform === 'win32' });
    return probe.status === 0 ? probe.stdout.trim() : undefined;
}

/**
 * Finds the validator package folder.
 * @param {string | undefined} explicitDirectory - Folder from --validator-dir.
 * @returns {string | undefined} Package folder, or undefined when not installed.
 */
function findValidator(explicitDirectory) {
    const roots = [explicitDirectory, process.env[VALIDATOR_DIRECTORY_VARIABLE], SCRIPT_DIRECTORY].filter(Boolean);
    const candidates = roots.flatMap((root) => [root, path.join(root, VALIDATOR_PACKAGE), path.join(root, 'node_modules', VALIDATOR_PACKAGE)]);
    const isPackage = (folder) => existsSync(path.join(folder, 'package.json'))
        && JSON.parse(readFileSync(path.join(folder, 'package.json'), 'utf8')).name === VALIDATOR_PACKAGE;
    const local = candidates.find(isPackage);
    if (local) return local;
    const globalRoot = globalNodeModules();
    const globalPackage = globalRoot ? path.join(globalRoot, VALIDATOR_PACKAGE) : undefined;
    return globalPackage && isPackage(globalPackage) ? globalPackage : undefined;
}

/**
 * Validates a file and summarises the report.
 * @param {object} validator - The gltf-validator module.
 * @param {{ file: string, maxIssues: number, ignored: string[] }} options - Parsed options.
 * @returns {Promise<object>} Summary.
 */
async function validate(validator, options) {
    const file = path.resolve(options.file);
    const report = await validator.validateBytes(new Uint8Array(readFileSync(file)), {
        uri: path.basename(file),
        maxIssues: options.maxIssues,
        ignoredIssues: options.ignored,
        externalResourceFunction: async (uri) => new Uint8Array(readFileSync(path.resolve(path.dirname(file), decodeURIComponent(uri)))),
    });
    const issues = report.issues ?? {};
    const errors = issues.numErrors ?? 0;
    return {
        ok: true,
        pass: errors === 0,
        file,
        validator_version: report.validatorVersion,
        errors,
        warnings: issues.numWarnings ?? 0,
        infos: issues.numInfos ?? 0,
        hints: issues.numHints ?? 0,
        truncated: Boolean(issues.truncated),
        ignored: options.ignored,
        issues: (issues.messages ?? []).map((message) => ({
            code: message.code,
            severity: SEVERITY_NAMES[message.severity] ?? String(message.severity),
            pointer: message.pointer,
            message: message.message,
        })),
        info: report.info ?? {},
    };
}

/**
 * Runs the validation and returns the exit code.
 * @returns {Promise<number>} Exit code.
 */
async function main() {
    let options;
    try {
        options = parseArguments(process.argv.slice(2));
    } catch (error) {
        emit({ ok: false, error: `bad options: ${error.message}` });
        return EXIT_BAD_OPTIONS;
    }
    if (!existsSync(options.file)) {
        emit({ ok: false, error: `file not found: ${path.resolve(options.file)}` });
        return EXIT_FAILED;
    }
    const packageFolder = findValidator(options.validatorDirectory);
    if (!packageFolder) {
        emit({ ok: true, pass: true, skipped: true, file: path.resolve(options.file),
            reason: `the Khronos glTF-Validator is not installed; run: ${INSTALL_HINT}` });
        return EXIT_PASSED;
    }
    try {
        const validator = createRequire(import.meta.url)(packageFolder);
        const result = await validate(validator, options);
        emit(result);
        return result.pass ? EXIT_PASSED : EXIT_FAILED;
    } catch (error) {
        emit({ ok: false, error: `validation failed: ${error?.message ?? error}` });
        return EXIT_FAILED;
    }
}

process.exitCode = await main();
