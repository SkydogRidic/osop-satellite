# Build inside a private copy of project/. No generated autotools files required.
CXXFLAGS := -O2 -std=c++11 -pthread -pedantic -Wall -Wextra -Werror=return-type
CPPFLAGS := -Isrc -MMD -MP
COMMON := src/address.o src/file_descriptor.o src/poller.o src/socket.o src/timestamp.o datagrump/contest_message.o

.PHONY: all
all: sender receiver
sender: datagrump/sender.o datagrump/controller.o datagrump/loss_recovery.o datagrump/scheduler.o $(COMMON)
	$(CXX) $(CXXFLAGS) $^ -o $@
ifeq ($(LAB_GRADED),1)
# The official runner starts the student module separately. The process
# recording application delivery does not include or link either student file.
all: reorder-worker
datagrump/receiver-graded.o: datagrump/receiver.cc
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -DLAB_GRADED_RECEIVER -c $< -o $@
reorder-worker: datagrump/reorder_worker.o datagrump/reorder.o $(COMMON)
	$(CXX) $(CXXFLAGS) $^ -o $@
receiver: datagrump/receiver-graded.o $(COMMON)
else
receiver: datagrump/receiver.o datagrump/reorder.o $(COMMON)
endif
	$(CXX) $(CXXFLAGS) $^ -o $@

-include $(wildcard src/*.d datagrump/*.d)
