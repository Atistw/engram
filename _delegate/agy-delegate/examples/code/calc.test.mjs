import test from 'node:test';
import assert from 'node:assert/strict';
import { add } from './calc.mjs';
test('positive integers', () => assert.equal(add(2, 3), 5));
test('negative operands', () => assert.equal(add(-2, 3), 1));
test('zero', () => assert.equal(add(0, 0), 0));
