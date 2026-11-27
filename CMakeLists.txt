# Crane scheduling with the Solventia engine (release/lib branch, consumed as a library).
# Configure: cmake -S . -B build [-DSOLVENTIA_GIT=<repository>] [-DSOLVENTIA_TAG=<tag>]
# Build:     cmake --build build --config Release --parallel 8
cmake_minimum_required(VERSION 3.28)
project(crane_scheduling CXX)

set(SOLVENTIA_GIT "https://github.com/Solentia-GmbH/Solventia.git" CACHE STRING "Solventia repository: a URL or a local path")
set(SOLVENTIA_TAG "lib-0.1.0" CACHE STRING "Tag, branch or commit of the library release (release/lib)")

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
