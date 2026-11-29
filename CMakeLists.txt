# Crane scheduling with the Solventia engine, consumed as a library. The track decoder needs
# lib-0.3.0 or later (a tape sized by the lambda, up to 1024 scan parts, Int()); the extended
# model's zones need its memo in the constraint form hash (Form::lambda).
# Configure: cmake -S . -B build [-DSOLVENTIA_GIT=<repository>] [-DSOLVENTIA_TAG=<tag>]
# Build:     cmake --build build --config Release --parallel 8
cmake_minimum_required(VERSION 3.28)
project(crane_scheduling CXX)

set(SOLVENTIA_GIT "https://github.com/Solentia-GmbH/Solventia.git" CACHE STRING "Solventia repository: a URL or a local path")
set(SOLVENTIA_TAG "lib-0.3.0" CACHE STRING "Tag, branch or commit of Solventia")

include(FetchContent)
FetchContent_Declare(solventia
  GIT_REPOSITORY ${SOLVENTIA_GIT}
  GIT_TAG ${SOLVENTIA_TAG}
  GIT_SHALLOW FALSE
  SOURCE_SUBDIR prototypes/engine)   # the engine only: no models, bench or tests
FetchContent_MakeAvailable(solventia)

add_executable(crane_run src/run.cpp src/model.cpp src/data.cpp src/check.cpp)
target_link_libraries(crane_run PRIVATE solventia::solventia)
target_compile_features(crane_run PRIVATE cxx_std_20)
if(MSVC)
  target_compile_options(crane_run PRIVATE /W4 /bigobj)
endif()

# The extended model (docs/extended-model.md): options A-F from a JSON sidecar; plans are checked
# by bench/check_ext.py.
add_executable(crane_run_ext src/run_ext.cpp src/model_ext.cpp src/options.cpp src/data.cpp)
target_link_libraries(crane_run_ext PRIVATE solventia::solventia)
target_compile_features(crane_run_ext PRIVATE cxx_std_20)
if(MSVC)
  target_compile_options(crane_run_ext PRIVATE /W4 /bigobj)
endif()
