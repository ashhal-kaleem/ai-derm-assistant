// The one piece of state that outlives a view.
//
// A scan and its result are the same journey, so the result is held in memory
// for as long as the tab is open. Nothing is written to storage: a reload
// starts a fresh scan, which is the honest behaviour for a medical tool.

let lastScan = null;

export function setScan(scan) {
  // The previous preview's object URL dies with the previous scan, never
  // earlier: the result view is still showing it while this runs.
  if (
    lastScan &&
    lastScan.photo &&
    lastScan.photo !== scan.photo &&
    lastScan.photo.indexOf("blob:") === 0
  ) {
    URL.revokeObjectURL(lastScan.photo);
  }
  lastScan = scan;
}

export function getScan() {
  return lastScan;
}

export function clearScan() {
  if (lastScan && lastScan.photo && lastScan.photo.indexOf("blob:") === 0) {
    URL.revokeObjectURL(lastScan.photo);
  }
  lastScan = null;
}
