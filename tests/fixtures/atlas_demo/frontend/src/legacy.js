const path = require("path");
const { formatPrice } = require("./utils/format");

module.exports = function legacy(v) {
  return path.join("a", formatPrice(v));
};
