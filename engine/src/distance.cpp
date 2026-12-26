#include "devsupport/engine/distance.hpp"

#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace devsupport::engine {

double DotProduct(std::span<const float> a, std::span<const float> b) {
  if (a.size() != b.size()) {
    throw std::invalid_argument("vector dimensions must match");
  }
  double sum = 0;
  for (size_t i = 0; i < a.size(); ++i) {
    sum += static_cast<double>(a[i]) * b[i];
  }
  return sum;
}

double SquaredL2(std::span<const float> a, std::span<const float> b) {
  if (a.size() != b.size()) {
    throw std::invalid_argument("vector dimensions must match");
  }
  double sum = 0;
  for (size_t i = 0; i < a.size(); ++i) {
    const double delta = static_cast<double>(a[i]) - b[i];
    sum += delta * delta;
  }
  return sum;
}

void Normalize(std::span<float> vector) {
  const double norm = std::sqrt(DotProduct(vector, vector));
  if (norm == 0 || !std::isfinite(norm)) {
    throw std::invalid_argument("normalization requires a finite nonzero vector");
  }
  for (float& value : vector) {
    value = static_cast<float>(value / norm);
  }
}

}  // namespace devsupport::engine
