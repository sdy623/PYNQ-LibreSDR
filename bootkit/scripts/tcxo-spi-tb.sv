`timescale 1ns/1ps
// DAC5311, AVDD=3.3 V: check the existing serial engine without editing it.
module tcxo_spi_tb;
    reg clk = 0;
    always #2.5 clk = ~clk;
    reg [15:0] dat = 16'habcd;
    wire sclk, mosi, sync_n;
    DACx311_auto_spi dut(.clk(clk), .dat(dat), .sclk(sclk), .mosi(mosi), .sync_n(sync_n));
    realtime last_sclk_edge = 0, last_sclk_fall = 0, last_data_change = 0;
    realtime last_sync_rise = 0, last_sample = 0;
    reg [15:0] received = 0, expected = 0;
    integer bits = 0, transfers = 0;
    real min_pulse = 1e9, min_setup = 1e9, min_hold = 1e9, min_sync_high = 1e9;

    always @(posedge sclk or negedge sclk) begin
        if (last_sclk_edge > 0 && $realtime > 100) begin
            if ($realtime-last_sclk_edge < 25.0) $fatal(1, "SCLK pulse below 25 ns");
            if ($realtime-last_sclk_edge < min_pulse) min_pulse = $realtime-last_sclk_edge;
        end
        last_sclk_edge = $realtime;
    end
    always @(mosi) begin
        if (last_sample > 0) begin
            if ($realtime-last_sample < 4.5) $fatal(1, "DIN hold below 4.5 ns");
            if ($realtime-last_sample < min_hold) min_hold = $realtime-last_sample;
        end
        last_data_change = $realtime;
    end
    always @(negedge sync_n) begin
        if (last_sync_rise > 0) begin
            if ($realtime-last_sync_rise < 50.0) $fatal(1, "SYNC high below 50 ns");
            if ($realtime-last_sync_rise < min_sync_high) min_sync_high = $realtime-last_sync_rise;
        end
        if (last_sample > 0 && $realtime-last_sample < 100.0)
            $fatal(1, "16th falling SCLK to next SYNC falling below 100 ns");
        expected = {2'b00, dut.ldat[15:2]};
        bits = 0;
        received = 0;
    end
    always @(negedge sclk) begin
        if (last_sclk_fall > 0 && $realtime-last_sclk_fall < 50.0)
            $fatal(1, "SCLK cycle below 50 ns");
        last_sclk_fall = $realtime;
        if (sync_n === 1'b0) begin
            if ($realtime-last_data_change < 5.0) $fatal(1, "DIN setup below 5 ns");
            if ($realtime-last_data_change < min_setup) min_setup = $realtime-last_data_change;
            received = {received[14:0], mosi};
            bits = bits+1;
            last_sample = $realtime;
        end
    end
    always @(posedge sync_n) begin
        last_sync_rise = $realtime;
        if (bits != 0) begin
            if (bits != 16) $fatal(1, "Transfer has %0d bits, expected 16", bits);
            if (received !== expected) $fatal(1, "Payload %h expected %h", received, expected);
            transfers = transfers+1;
        end
    end
    initial begin
        #10000 dat = 16'h5a3c;
        #10000 dat = 16'hffff;
        #10000 dat = 16'h0000;
        #10000;
        if (transfers < 20) $fatal(1, "Insufficient completed transfers");
        $display("TCXO_SPI_PASS transfers=%0d pulse_min_ns=%0.3f setup_min_ns=%0.3f hold_min_ns=%0.3f sync_high_min_ns=%0.3f",
                 transfers, min_pulse, min_setup, min_hold, min_sync_high);
        $finish;
    end
endmodule
