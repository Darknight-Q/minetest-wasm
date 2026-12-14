function isAllowedDestination(host, port, target, targetReady) {
  return targetReady && host === target.host && port === target.port;
}

module.exports = { isAllowedDestination };
