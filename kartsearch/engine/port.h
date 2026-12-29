// The few words that depend on the kind of graphics card: this is the version for Nvidia (CUDA). A port brings a file like this one and nothing else in this folder.
#pragma once
#define FN static __device__ __forceinline__            // a small function
#define BIG_FN static __device__                        // a big function, not copied into every place that calls it
#define KERNEL extern "C" __global__ void               // a program that the computer can start (Card.call)
#define FIXED __constant__                              // what the computer fills before (Card.put) and no program changes
#define ROOM __device__                                 // the same, but too big for FIXED
#define TABLE static const __device__                   // a small table that stands in the source
#define THREAD_ID (blockIdx.x * blockDim.x + threadIdx.x)
#define ATOMIC_ADD(at, v) atomicAdd(at, v)              // gives what stood there before
#define ATOMIC_MAX64(at, v) atomicMax(at, v)
#define ATOMIC_MIN64(at, v) atomicMin(at, v)
#define KART_FN FN                                      // kart.h and left.h also compile as plain C++
struct Four { float4 v; };                              // 16 bytes that the card reads and writes at once
FN Four read16(const void* from) { Four f; f.v = *(const float4*)from; return f; }
FN void write16(void* to, Four f) { *(float4*)to = f.v; }
typedef uint4 Word4;                                    // the buttons of 16 frames: x, y, z, w
FN Word4 word4(unsigned a, unsigned b, unsigned c, unsigned d) { return make_uint4(a, b, c, d); }
