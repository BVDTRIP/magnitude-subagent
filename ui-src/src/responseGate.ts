// A request may update the UI only while the intent it belongs to is current.
export function createResponseGate() {
  let revision = 0;
  const capture = () => {
    const issued = revision;
    return () => revision === issued;
  };
  return {
    capture,
    begin() {
      revision += 1;
      return capture();
    },
    invalidate() {
      revision += 1;
    },
  };
}
