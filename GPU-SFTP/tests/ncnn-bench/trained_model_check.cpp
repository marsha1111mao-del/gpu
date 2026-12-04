// SPDX-License-Identifier: BSD-3-Clause
/* Real-weight inference with a full CPU/GPU output comparison. */
#include "gpu.h"
#include "net.h"
#include "persistent_control.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <numeric>
#include <vector>

using Clock = std::chrono::steady_clock;

static void configure(ncnn::Net &net, bool gpu)
{
	net.opt.num_threads = 1;
	net.opt.use_vulkan_compute = gpu;
	net.opt.use_fp16_packed = false;
	net.opt.use_fp16_storage = false;
	net.opt.use_fp16_arithmetic = false;
	net.opt.use_bf16_storage = false;
	net.opt.use_packing_layout = false;
	if (gpu)
		net.set_vulkan_device(0);
}

static int infer(ncnn::Net &net, const ncnn::Mat &input,
		 std::vector<float> &values, double &milliseconds)
{
	const auto start = Clock::now();
	ncnn::Extractor extractor = net.create_extractor();
	int ret = extractor.input("in0", input);
	ncnn::Mat output;

	if (!ret)
		ret = extractor.extract("out0", output);
	if (ret)
		return ret;
	if (output.empty() || output.total() != 1000 || output.elempack != 1)
		return -1;
	values.assign(static_cast<const float *>(output),
		      static_cast<const float *>(output) + 1000);
	for (float value : values)
		if (!std::isfinite(value))
			return -1;
	milliseconds =
		std::chrono::duration<double, std::milli>(Clock::now() - start)
			.count();
	return 0;
}

static int run(const char *param, const char *weights, unsigned int warmup,
	       unsigned int iterations)
{
	PersistentControl control;
	if (!control.initialize())
		return 10;
	if (ncnn::get_gpu_count() < 1)
		return 2;
	const ncnn::GpuInfo &info = ncnn::get_gpu_info(0);
	std::printf("TRAINED_MODEL_DEVICE=%s driver=%s api=%u\n",
		    info.device_name(), info.driver_name(), info.api_version());
	if (!std::strstr(info.device_name(), "Mali-G610") ||
	    std::strcmp(info.driver_name(), "panvk"))
		return 2;

	// This deterministic tensor checks numerical execution, not image accuracy.
	unsigned long input_seed = 0;
	if (const char *seed = std::getenv("GPU_NATIVE_INPUT_SEED")) {
		char *end = nullptr;
		errno = 0;
		input_seed = std::strtoul(seed, &end, 10);
		if (errno || !seed[0] || *end || input_seed > 10000)
			return 13;
	}
	ncnn::Mat input(224, 224, 3);
	if (input.empty())
		return 3;
	for (int channel = 0; channel < 3; channel++) {
		float *plane = input.channel(channel);
		for (int index = 0; index < 224 * 224; index++)
			plane[index] = input_seed == 1 ? 0.f :
				((index * 17 + channel * 29 + int(input_seed) * 13) % 251 - 125) / 125.f;
	}
	std::printf("TRAINED_MODEL_INPUT seed=%lu\n", input_seed);

	ncnn::Net cpu;
	configure(cpu, false);
	if (cpu.load_param(param) || cpu.load_model(weights))
		return 4;
	std::vector<float> reference;
	double cpu_ms = 0;
	if (infer(cpu, input, reference, cpu_ms))
		return 5;
	const auto top1 = [](const std::vector<float> &values) {
		return std::distance(values.begin(),
				     std::max_element(values.begin(),
						      values.end()));
	};
	uint64_t reference_digest = 14695981039346656037ULL;
	for (float value : reference) {
		uint32_t bits = 0;
		std::memcpy(&bits, &value, sizeof(bits));
		for (unsigned int shift = 0; shift < 32; shift += 8)
			reference_digest = (reference_digest ^ ((bits >> shift) & 255U)) * 1099511628211ULL;
	}
	std::printf("TRAINED_MODEL_CPU_REFERENCE=PASS count=%zu top1=%td digest=%016llx\n",
		    reference.size(), top1(reference), (unsigned long long)reference_digest);
	cpu.clear();

	ncnn::Net gpu;
	configure(gpu, true);
	if (gpu.load_param(param) || gpu.load_model(weights))
		return 6;
	std::vector<float> values;
	std::vector<double> times;
	std::vector<long long> starts, ends;
	times.reserve(iterations);
	starts.reserve(iterations);
	ends.reserve(iterations);
	auto batch_start = Clock::now();
	double max_absolute = 0, max_relative_l2 = 0, min_cosine = 1;
	for (unsigned int iteration = 0; iteration < warmup + iterations;
	     iteration++) {
		if (iteration == warmup) {
			if (!control.ready(warmup, iterations))
				return 11;
			batch_start = Clock::now();
		}
		double elapsed = 0;
		const auto start = Clock::now();
		if (infer(gpu, input, values, elapsed))
			return 7;
		const auto end = Clock::now();
		double squared_error = 0, ref_norm = 0, norm = 0, dot = 0;
		double absolute = 0, ref_max = 0;
		for (size_t i = 0; i < reference.size(); i++) {
			const double delta = values[i] - reference[i];
			absolute = std::max(absolute, std::abs(delta));
			ref_max = std::max(ref_max,
					   std::abs(double(reference[i])));
			squared_error += delta * delta;
			ref_norm += double(reference[i]) * reference[i];
			norm += double(values[i]) * values[i];
			dot += double(reference[i]) * values[i];
		}
		if (ref_norm == 0 || norm == 0)
			return 8;
		const double relative_l2 = std::sqrt(squared_error / ref_norm);
		const double cosine = dot / std::sqrt(ref_norm * norm);
		max_absolute = std::max(max_absolute, absolute);
		max_relative_l2 = std::max(max_relative_l2, relative_l2);
		min_cosine = std::min(min_cosine, cosine);
		if (absolute > 0.01 + 0.005 * ref_max || relative_l2 > 0.005 ||
		    cosine < 0.999 || top1(values) != top1(reference)) {
			std::printf(
				"TRAINED_MODEL_NUMERICAL=FAIL iteration=%u "
				"max_abs=%.9g relative_l2=%.9g cosine=%.9g\n",
				iteration, absolute, relative_l2, cosine);
			return 9;
		}
		if (iteration >= warmup) {
			times.push_back(elapsed);
			starts.push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(start.time_since_epoch()).count());
			ends.push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(end.time_since_epoch()).count());
		}
	}
	const double hot_ms = std::chrono::duration<double, std::milli>(Clock::now() - batch_start).count();
	if (!control.notify_complete())
		return 12;
	// Excludes model loading and warmup; includes every suspended interval.
	std::printf("TRAINED_MODEL_HOT_BATCH iterations=%u wall_ms=%.6f pid=%ld\n",
		iterations, hot_ms, long(getpid()));
	for (size_t i = 0; i < times.size(); i++)
		std::printf("TRAINED_MODEL_SAMPLE index=%zu start_ns=%lld end_ns=%lld inference_ms=%.6f\n",
			i, starts[i], ends[i], times[i]);
	std::sort(times.begin(), times.end());
	const double mean =
		std::accumulate(times.begin(), times.end(), 0.) / times.size();
	std::printf("TRAINED_MODEL_NUMERICAL=PASS count=1000 max_abs=%.9g "
		    "relative_l2=%.9g cosine=%.9g top1=%td\n",
		    max_absolute, max_relative_l2, min_cosine, top1(values));
	std::printf("TRAINED_MODEL_TIMING warmup=%u iterations=%u min_ms=%.6f "
		    "median_ms=%.6f p95_ms=%.6f max_ms=%.6f mean_ms=%.6f\n",
		    warmup, iterations, times.front(), times[times.size() / 2],
		    times[(95 * times.size() + 99) / 100 - 1], times.back(),
		    mean);
	if (!control.cleanup())
		return 12;
	std::puts("TRAINED_MODEL_RESULT=PASS source=REAL_WEIGHTS "
		  "reference=CLIENT_CPU output=ALL_1000 "
		  "scope=NUMERICAL_EXECUTION_NOT_DATASET_ACCURACY");
	return 0;
}

int main(int argc, char **argv)
{
	if (argc != 5)
		return 1;
	char *end = nullptr;
	unsigned long warmup = std::strtoul(argv[3], &end, 10);
	if (!argv[3][0] || *end || warmup > 100)
		return 1;
	unsigned long iterations = std::strtoul(argv[4], &end, 10);
	if (!argv[4][0] || *end || iterations < 1 || iterations > 1000)
		return 1;
	std::setvbuf(stdout, nullptr, _IOLBF, 0);
	const int ret = run(argv[1], argv[2], warmup, iterations);
	ncnn::destroy_gpu_instance();
	if (ret)
		std::printf("TRAINED_MODEL_RESULT=FAIL code=%d\n", ret);
	return ret;
}
