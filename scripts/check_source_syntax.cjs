#!/usr/bin/env node
'use strict';

// Parse every maintained provider source without executing browser-dependent code.
const { readdirSync, readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const root = join(__dirname, '..', 'sources');
const providers = readdirSync(root, { withFileTypes: true })
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .sort();

let failed = false;
for (const provider of providers) {
  const filename = join(root, provider, 'index.js');
  try {
    new vm.Script(readFileSync(filename, 'utf8'), { filename });
    process.stdout.write(`✓ ${provider}\n`);
  } catch (error) {
    failed = true;
    process.stderr.write(`✗ ${provider}: ${error.message}\n`);
  }
}

if (failed) process.exitCode = 1;
else process.stdout.write(`Validated syntax for ${providers.length} provider sources.\n`);
