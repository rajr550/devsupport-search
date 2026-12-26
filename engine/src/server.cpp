#include <grpcpp/grpcpp.h>

#include <iostream>

#include "devsupport/engine/durable.hpp"
#include "vector_index.grpc.pb.h"

namespace de = devsupport::engine;
namespace rpc = devsupport::engine::v1;
using grpc::ServerContext;
using grpc::Status;
class Service final : public rpc::VectorIndex::Service {
  de::DurableIndex db;
  template <class Fn>
  Status Run(Fn fn) {
    try {
      fn();
      return Status::OK;
    } catch (const std::invalid_argument& e) {
      return {grpc::StatusCode::INVALID_ARGUMENT, e.what()};
    } catch (const std::exception& e) {
      return {grpc::StatusCode::INTERNAL, e.what()};
    }
  }

 public:
  Service(const char* dir, uint32_t dim, uint64_t segment)
      : db(dir, dim, de::Metric::kInnerProduct, segment) {}
  Status Compact(ServerContext*, const rpc::CompactRequest*, rpc::CompactResponse* out) override {
    return Run([&] { out->set_last_applied_seqno(db.Compact()); });
  }
  Status Insert(ServerContext*, const rpc::InsertRequest* r, rpc::InsertResponse* out) override {
    return Run([&] {
      std::vector<de::Item> items;
      for (auto& i : r->items())
        items.push_back({i.label(), {i.vector().begin(), i.vector().end()}});
      out->set_applied_seqno(db.Insert(items));
    });
  }
  Status Delete(ServerContext*, const rpc::DeleteRequest* r, rpc::DeleteResponse* out) override {
    return Run(
        [&] { out->set_applied_seqno(db.Delete({r->labels().data(), size_t(r->labels_size())})); });
  }
  Status Search(ServerContext*, const rpc::SearchRequest* r, rpc::SearchResponse* out) override {
    return Run([&] {
      if (r->k() > 4096 || r->ef_search() > 16384)
        throw std::invalid_argument("search limit exceeded");
      auto [hits, seq] = db.Search({r->vector().data(), size_t(r->vector_size())}, r->k(),
                                   r->ef_search() ? r->ef_search() : 64);
      out->set_index_seqno(seq);
      for (auto hit : hits) {
        auto p = out->add_hits();
        p->set_label(hit.label);
        p->set_score(hit.score);
      }
    });
  }
  Status Snapshot(ServerContext*, const rpc::SnapshotRequest*,
                  rpc::SnapshotResponse* out) override {
    return Run([&] {
      auto [path, seq] = db.Snapshot();
      out->set_path(path);
      out->set_last_applied_seqno(seq);
    });
  }
  Status Stats(ServerContext*, const rpc::StatsRequest*, rpc::StatsResponse* out) override {
    return Run([&] {
      auto s = db.GetStats();
      out->set_nodes(s.nodes);
      out->set_deleted(s.deleted);
      out->set_dim(s.dim);
      out->set_last_applied_seqno(s.seq);
    });
  }
};
int main(int argc, char** argv) {
  if (argc != 4 && argc != 5) {
    std::cerr << "usage: vector_server DIRECTORY DIM ADDRESS [SEGMENT_BYTES]\n";
    return 2;
  }
  Service service(argv[1], std::stoul(argv[2]), argc == 5 ? std::stoull(argv[4]) : 64ULL << 20);
  grpc::ServerBuilder builder;
  builder.AddListeningPort(argv[3], grpc::InsecureServerCredentials());
  builder.RegisterService(&service);
  auto server = builder.BuildAndStart();
  if (!server) return 1;
  server->Wait();
}
