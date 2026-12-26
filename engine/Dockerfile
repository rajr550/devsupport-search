FROM ubuntu:24.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends g++ cmake ninja-build pkg-config libgrpc++-dev libprotobuf-dev protobuf-compiler-grpc
COPY engine /src
RUN cmake -S /src -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DBUILD_GRPC=ON && cmake --build /build -j2
FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends libgrpc++-dev libprotobuf-dev && mkdir /index && chown 10001 /index
COPY --from=build /build/vector_server /usr/bin/vector_server
USER 10001
ENTRYPOINT ["vector_server","/index","384","0.0.0.0:50051"]
