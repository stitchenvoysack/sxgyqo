// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { createRoadLayout } from './cityNavigation.js';

/** Renderer and walkers must use the same illustrative street geometry. */
export function planCityStreets(instances) {
  return createRoadLayout(instances).scenery;
}
