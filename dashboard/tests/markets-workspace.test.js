// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  filterMarketRows,
  normalizeMarketsWorkspace,
} from "../src/workspaces/marketsWorkspaceModel.js";

const marketsWorkspaceSource = readFileSync(
  new URL("../src/workspaces/MarketsWorkspace.tsx", import.meta.url),
  "utf8",
);

test("MarketsWorkspace status filter exposes expired and cancelled options", () => {
  const statusSelect = marketsWorkspaceSource.match(
    /<label>Status\s*<select[\s\S]*?<\/select>\s*<\/label>/,
  )?.[0];
  assert.ok(statusSelect, "Status filter select is present");

  const values = [...statusSelect.matchAll(/<option value="([^"]*)">/g)].map(match => match[1]);
  assert.deepEqual(values, ["", "open", "partial", "filled", "expired", "cancelled"]);
  assert.match(statusSelect, /<option value="expired">Expired<\/option>/);
  assert.match(statusSelect, /<option value="cancelled">Cancelled<\/option>/);
});

test("market row filtering supports expired and cancelled orders alongside open, partial, and filled", () => {
  const model = normalizeMarketsWorkspace({
    orders: [
      { id: 1, tick: 1, firm_id: 1, side: "sell", qty: 10, qty_remaining: 10, limit_price_cents: 100, status: "expired" },
      { id: 2, tick: 2, firm_id: 1, side: "buy", qty: 10, qty_remaining: 10, limit_price_cents: 100, status: "cancelled" },
      { id: 3, tick: 3, firm_id: 1, side: "buy", qty: 10, qty_remaining: 6, limit_price_cents: 100, status: "partial" },
      { id: 4, tick: 4, firm_id: 1, side: "sell", qty: 10, qty_remaining: 0, limit_price_cents: 100, status: "filled" },
      { id: 5, tick: 5, firm_id: 1, side: "buy", qty: 10, qty_remaining: 10, limit_price_cents: 100, status: "open" },
    ],
    fx_orders: [
      { id: 6, tick: 1, pair: "USD/CAD", side: "sell", qty: 10, qty_remaining: 10, status: "expired" },
      { id: 7, tick: 2, pair: "USD/CAD", side: "buy", qty: 10, qty_remaining: 10, status: "cancelled" },
    ],
  });

  assert.deepEqual(filterMarketRows(model.orders, { status: "expired" }).map(row => row.id), [1]);
  assert.deepEqual(filterMarketRows(model.orders, { status: "cancelled" }).map(row => row.id), [2]);
  assert.deepEqual(filterMarketRows(model.orders, { status: "partial" }).map(row => row.id), [3]);
  assert.deepEqual(filterMarketRows(model.orders, { status: "filled" }).map(row => row.id), [4]);
  assert.deepEqual(filterMarketRows(model.orders, { status: "open" }).map(row => row.id), [5]);
  assert.deepEqual(filterMarketRows(model.orders, { side: "buy", status: "cancelled" }).map(row => row.id), [2]);
  assert.deepEqual(filterMarketRows(model.orders, { side: "sell", status: "cancelled" }), []);
  assert.deepEqual(filterMarketRows(model.fxOrders, { status: "expired" }).map(row => row.id), [6]);
  assert.deepEqual(filterMarketRows(model.fxOrders, { status: "cancelled" }).map(row => row.id), [7]);
});
