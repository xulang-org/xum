PATH := /opt/homebrew/bin:/usr/local/bin:$(PATH)
export PATH

XU_DEV_ROOT ?= $(shell python3 tools/find_xu_sdk.py --print-root --fallback)
XU ?= $(XU_DEV_ROOT)/bin/xu
XU_ENV := XU_ROOT="$(XU_DEV_ROOT)" XU_STDLIB_ROOT="$(XU_DEV_ROOT)/src" XUPATH="$(XU_DEV_ROOT)/src"

.PHONY: sdk-check native build check test bench bench-m1 bench-m2 bench-m3 bench-m4 bench-m5 bench-m6 bench-m7 bench-m8 bench-m9 bench-m10 bench-m11 bench-m12 bench-m13 bench-m14 bench-m15 bench-m16 bench-m17 bench-m18 bench-m19 bench-m20 bench-m21 bench-m22 bench-m23 bench-m24 bench-m25 bench-m26 bench-m27 bench-m28 bench-m29 bench-m30 bench-m31 bench-m32 bench-m33 bench-m34 bench-m35 bench-m36 bench-m37 bench-m38 bench-m39 bench-m40 bench-m41 bench-m42 bench-m43 bench-m44 bench-m45 bench-m46 bench-m47 bench-avatar-live bench-compat bench-agent bench-ffmpeg bench-linux build-linux build-windows verify-all clean

sdk-check:
	@python3 tools/find_xu_sdk.py --verify "$(XU_DEV_ROOT)"

native:
	python3 native/build.py

build: sdk-check native
	$(XU_ENV) $(XU) build cmd/xum/main.xu -o xum

check: sdk-check
	$(XU_ENV) $(XU) check cmd/xum/main.xu

test: sdk-check native
	$(XU_ENV) $(XU) run tests/test_all.xu

bench: build
	python3 bench/run_m0_verify.py

bench-m1: build
	python3 bench/run_m1_verify.py

bench-m2: build
	python3 bench/run_m2_verify.py

bench-m3: build
	python3 bench/run_m3_verify.py

bench-m4: build
	python3 bench/run_m4_verify.py

bench-m5: build
	python3 bench/run_m5_verify.py

bench-m6: build
	python3 bench/run_m6_verify.py

bench-m7: build
	python3 bench/run_m7_verify.py

bench-m8: build
	python3 bench/run_m8_verify.py

bench-m9: build
	python3 bench/run_m9_verify.py

bench-m10: build
	python3 bench/run_m10_verify.py

bench-m11: build
	python3 bench/run_m11_verify.py

bench-m12: build
	python3 bench/run_m12_verify.py

bench-m13: build
	python3 bench/run_m13_verify.py

bench-m14: build
	python3 bench/run_m14_verify.py

bench-m15: build
	python3 bench/run_m15_verify.py

bench-m16: build
	python3 bench/run_m16_verify.py

bench-m17: build
	python3 bench/run_m17_verify.py

bench-m18: build
	python3 bench/run_m18_verify.py

bench-m19: build
	python3 bench/run_m19_verify.py

bench-m20: build
	python3 bench/run_m20_verify.py

bench-m21: build
	python3 bench/run_m21_verify.py

bench-m22: build
	python3 bench/run_m22_verify.py

bench-m23: build
	python3 bench/run_m23_verify.py

bench-m24: build
	python3 bench/run_m24_verify.py

bench-m25: build
	python3 bench/run_m25_verify.py

bench-m26: build
	python3 bench/run_m26_verify.py

bench-m27: build
	python3 bench/run_m27_verify.py

bench-m28: build
	python3 bench/run_m28_verify.py

bench-m29: build
	python3 bench/run_m29_verify.py

bench-m30: build
	python3 bench/run_m30_verify.py

bench-m31: build
	python3 bench/run_m31_verify.py

bench-m32: build
	python3 bench/run_m32_verify.py

bench-m33: build
	python3 bench/run_m33_verify.py

bench-m34: build
	python3 bench/run_m34_verify.py

bench-m35: build
	python3 bench/run_m35_verify.py

bench-m36: build
	python3 bench/run_m36_verify.py

bench-m37: build
	python3 bench/run_m37_verify.py

bench-m38: build
	python3 bench/run_m38_verify.py

bench-m39: build
	python3 bench/run_m39_verify.py

bench-m40: build
	python3 bench/run_m40_verify.py

bench-m41: build
	python3 bench/run_m41_verify.py

bench-m42: build
	python3 bench/run_m42_verify.py

bench-m43: build
	python3 bench/run_m43_verify.py

bench-m44: build
	python3 bench/run_m44_verify.py

bench-m45: build
	python3 bench/run_m45_verify.py

bench-m46: build
	python3 bench/run_m46_verify.py

bench-m47: build
	python3 bench/run_m47_verify.py

bench-avatar-live: build
	python3 bench/run_avatar_live_verify.py

bench-compat: build
	python3 bench/run_compat_verify.py

bench-agent: build
	python3 bench/run_agent_verify.py

bench-ffmpeg: build
	python3 bench/run_ffmpeg_benchmark.py --with-ffmpeg --reports-dir bench/reports

bench-linux: build-linux
	python3 bench/run_linux_arm64_verify.py

build-linux: sdk-check
	python3 native/build.py --target linux --out-dir dist/linux-arm64/native
	$(XU_ENV) $(XU) build --target linux-arm64 cmd/xum/main.xu -o dist/linux-arm64/xum

build-windows: sdk-check
	python3 native/build.py --target windows --out-dir dist/windows-x64/native
	$(XU_ENV) $(XU) build --target windows-x64 cmd/xum/main.xu -o dist/windows-x64/xum.exe

verify-all: check build test
	python3 bench/run_verify_all.py

clean:
	rm -rf xum dist bench/out_* .tmp* native/*.dylib native/*.so native/*.dll

.PHONY: site site-serve
site:
	python3 ../xulang-org/site-kit/build.py --repo . --output site/dist
site-serve: site
	python3 -m http.server 8090 --bind 127.0.0.1 --directory site/dist
