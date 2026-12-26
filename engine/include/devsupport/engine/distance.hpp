#pragma once

#include <span>

namespace devsupport::engine {

// Inputs to these kernels are finite. Accumulate in double, including the products.
double DotProduct(std::span<const float> a, std::span<const float> b);
double SquaredL2(std::span<const float> a, std::span<const float> b);

// Rejects zero and non-finite vectors without modifying them.
void Normalize(std::span<float> vector);

}  // namespace devsupport::engine
