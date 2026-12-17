// Invoke the upstream LiveHD pass.lean backend on a primitive with typed input
// pins. Only this adapter knows about the pipe protocol used by livehd_import.py.
#include "emit_legacy_fast_model.hpp"

#include <iostream>
#include <sstream>
#include <stdexcept>
#include <utility>

using namespace lean_export;

static std::string lower(const std::string &line) {
  using OpCode = std::pair<ScanOp, unsigned>;
  static const std::map<std::string, OpCode> ops = {
      {"and", {ScanOp::And, 2}}, {"or", {ScanOp::Or, 2}},
      {"xor", {ScanOp::Xor, 2}}, {"not", {ScanOp::Not, 1}},
      {"mux", {ScanOp::Mux, 3}}, {"eq", {ScanOp::EQ, 2}},
      {"add", {ScanOp::Sum, 2}}, {"sub", {ScanOp::Sum, 2}},
      {"mul", {ScanOp::Mult, 2}}, {"lt", {ScanOp::LT, 2}},
      {"gt", {ScanOp::GT, 2}}, {"shl", {ScanOp::SHL, 2}},
      {"resize", {ScanOp::Or, 1}}};
  std::istringstream request(line);
  std::string op;
  DesignScan scan;
  DesignNode node;
  if (!(request >> op >> node.width) || node.width == 0 || node.width > 256)
    throw std::invalid_argument("bad result width");
  const auto [kind, arity] = ops.at(op);
  node.op = kind;
  node.id = arity + 1;
  for (uint32_t k = 0; k < arity; k++) {
    uint32_t width;
    if (!(request >> width) || width == 0 || width > 256)
      throw std::invalid_argument("bad input width");
    if (kind == ScanOp::Mux && k == 0 && width != 1)
      throw std::invalid_argument("expected a one-bit mux selector");
    scan.inputs.push_back({"i" + std::to_string(k), k + 1, width});
    // LiveHD sum uses even slots for addends, odd slots for subtrahends.
    const uint32_t slot = op == "add" ? 2 * k : k;
    const uint32_t bank = kind == ScanOp::Sum ? slot % 2 : slot;
    node.operands.push_back({slot, bank, {PinKind::Input, k + 1, 0, width}});
  }
  if (std::string rest; request >> rest)
    throw std::invalid_argument("extra operands");
  scan.nodes.push_back(node);
  scan.outputs.push_back({"Y", node.id + 1, node.width,
                          PinRef{PinKind::Node, node.id, 0, node.width}});

  auto cert = build_certificate(scan, {});
  std::map<uint32_t, std::string> expressions;
  for (auto &source : cert.sources) {
    if (source.kind != SourceKind::Input)
      throw std::invalid_argument("unexpected generated source");
    expressions[source.id] = "@" + std::to_string(source.ordinal) + "@";
  }
  for (auto &n : cert.nodes) {
    expressions[n.id] = render_fast_expr(
        lower_fast_expr(cert, n), n,
        [&](uint32_t dependency) { return expressions.at(dependency); });
  }
  return expressions.at(cert.outputs.at(0).id);
}

int main() {
  try {
    for (std::string line; std::getline(std::cin, line);)
      std::cout << lower(line) << '\n';
  } catch (const std::exception &err) {
    std::cerr << err.what() << '\n';
    return 1;
  }
}
