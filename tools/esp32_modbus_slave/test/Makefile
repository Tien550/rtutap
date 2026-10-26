CXX ?= g++
CXXFLAGS ?= -O2 -Wall -Wextra -std=c++17 -I../src

SRCS = ../src/modbus_crc.cpp ../src/modbus_data.cpp ../src/modbus_core.cpp test_modbus_core.cpp
TARGET = test_modbus_core

all: run

$(TARGET): $(SRCS)
	$(CXX) $(CXXFLAGS) $(SRCS) -o $(TARGET) -lm

run: $(TARGET)
	./$(TARGET)

clean:
	rm -f $(TARGET)

.PHONY: all run clean

