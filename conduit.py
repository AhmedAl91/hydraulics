import math                                  # for basic mathematic operations
from constants import G, NU
from data_classes import HydraulicState, HydraulicResult, DownstreamBoundary

class Conduit:
    def __init__(self, id, position, downstream_width, upstream_width, downstream_invert, upstream_invert, 
                 max_depth=0.0, mannings_n=0.0, length=0.0, slope=0.0, fittings=None):

        self.id = id
        self.position = position
        self.length = length
        self.downstream_width = downstream_width
        self.upstream_width = upstream_width
        self.max_depth = max_depth
        self.mannings_n = mannings_n
        self.slope = slope
        self.downstream_invert = downstream_invert
        self.upstream_invert = upstream_invert
        self.fittings = fittings or []

    # Absracted methods for child classes - agnostic of geometry

    # def area(self, depth, x=0.0)
    # def wetted_perimeter(self, depth, x=0.0)
    # def top_width(self, depth, x=0.0)

    # Generic hydraulics

    def hydraulic_radius(self, depth, x=0.0):
        # Rh = A / P
        # Used for Manning friction slope of channels and partially filled pipes
        return self.area(depth, x) / self.wetted_perimeter(depth)

    def hydraulic_depth(self, depth, x=0.0):
        # Dh = A / T
        # Used for determining the Froude number
        A = self.area(depth, x)
        T = self.top_width(depth, x)

        if T <= 0: raise ValueError(f"{self.id}: Top width must be greater than zero.")

        return A / T 

    def velocity(self, flow, depth, x=0.0):
        # V = Q / A
        A = self.area(depth, x)
        if A <= 0: raise ValueError(f"{self.id}: Area must be greater than zero.")

        return flow / A 

    def z_value(self, x):
        # Used to estimate elevation for a given position of x
        # x = 0 at the upstream end, x = self.length at the downstream end
        return self.upstream_invert - self.slope * x

    def froude_number(self, flow, depth, x=0.0):
        # Fr = V / sqrt(G * Dh)
        # Used to assess flow regime in gradually varied flow (GVF)
        V = self.velocity(flow, depth, x)
        Dh = self.hydraulic_depth(depth, x)
        
        return V / math.sqrt(G * Dh)

    def manning_friction_slope(self, flow, depth, x=0.0):
        # Sf = (V * n / Rh ** (2/3)) ** 2
        # The rate of head loss per unit length; used for gradually varied flow (GVF)
        V = self.velocity(flow, depth, x)
        Rh = self.hydraulic_radius(depth, x)

        return (V * self.mannings_n / Rh ** (2/3)) ** 2

    def specific_energy(self, flow, depth, x=0.0):
        # E = H - z = y + velocity head
        # The hydraulic head minus the datum; used for estimated depth of a fluid at a boundary
        V = self.velocity(flow, depth, x)

        return depth + V**2 / (2 * G)

    def depth_from_energy(self, flow, available_energy, x=0.0, regime="subcritical", tolerance=1e-6, max_iterations=100):
        # Determine critical depth and minimum specific energy.
        yc = self.critical_depth(flow)
        Ec = self.specific_energy(flow, yc)

        # No physically valid steady depth exists for E < Ec at this flow.
        # Treat values at or below Ec as critical.

        energy_tolerance = 1e-3

        if available_energy < Ec - energy_tolerance:
            print(f"available_energy={available_energy}, Ec={Ec}, id={self.id}")
            raise ValueError(f"Insufficient energy estimated for Conduit, check parameters.")
        
        if abs(available_energy - Ec) <= energy_tolerance:
            return yc
        
        # E = y + velocity head(y), therefore implicit with y (as area depends on depth)

        # For E > Ec there are generally two roots:
            #
            #       supercritical root: y < yc
            #       subcritical root:   y > yc

        # Iteration is needed to solve for depth for a given specific energy at a target flow,
        # and this method handles both branches of the specific energy curve.

        # A hydraulic control may drive an initially subcritical flow toward
        # critical conditions. For example, an increase in bed elevation reduces
        # the available specific energy:

        #     H = z + E
        
        # neglecting losses, increasing z decreases E (ΔE ~= -Δz).
        
        # On the subcritical branch this causes depth to decrease and velocity
        # to increase until the minimum specific energy is reached at:
        
        #     y = yc, Fr = 1
        
        # NOTE: the notes on regime transition here are  not relevant for this method, 
        # but was useful notes for my own learning:
        
        # Downstream geometry/boundary conditions may then establish a
        # supercritical state, e.g. downstream of a hump, sluice gate,
        # steep-slope transition, or free overfall.
        
        # Once supercritical flow is established, its GVF profile should normally
        # be solved downstream because the downstream boundary cannot control
        # the upstream supercritical profile.
        
        # A hydraulic jump may subsequently transition the flow from
        # supercritical to subcritical, with increased depth, reduced velocity
        # and significant energy dissipation.

        def residual_energy(depth):
            return self.specific_energy(flow, depth, x) - available_energy

        # ---------------------------------
        # Subcritical regime 
        # ---------------------------------

        if regime == "subcritical":
            depth_low = yc                              # minimum energy = critical depth 
            depth_high = max(available_energy, 2 * yc)     # where large depth energy ~= depth, or double the critical depth

            while residual_energy(depth_high) < 0:
                depth_high *= 2

            # Iterative bisection 
            for _ in range(max_iterations):
                depth_mid = 0.5 * (depth_low + depth_high)
                residual = residual_energy(depth_mid)

                if abs(residual) < tolerance:
                    return depth_mid
                
                if residual < 0:
                    # Depth is too shallow
                    depth_low = depth_mid
                else:
                    # Depth is too deep
                    depth_high = depth_mid

        # ---------------------------------
        # Supercritical regime 
        # ---------------------------------

        elif regime == "supercritical":
            depth_low = max(yc * 1e-2, 1e-3)       # trial value of 1% of critical depth, or 1 mm
            depth_high = yc                        # limited by critical depth

            while residual_energy(depth_high) < 0:
                depth_high *= 2

            # Iterative bisection 
            for _ in range(max_iterations):
                depth_mid = 0.5 * (depth_low + depth_high)

                residual = residual_energy(depth_mid)

                if abs(residual) < tolerance:
                    return depth_mid
                
                if residual > 0:
                    # Depth is too shallow
                    depth_low = depth_mid
                else:
                    # Depth is too deep
                    depth_high = depth_mid

        else:
            raise ValueError(f"Unknown flow regime: {regime}")

        return 0.5 * (depth_low + depth_high)

    def critical_depth(self, flow, x=0.0, tolerance=1e-6, max_iterations=100):
        # Solve Fr = 1 using bisection
        # Froude decreases as depth increases (opposite direction to specific energy)

        def residual_froude(depth):
            return self.froude_number(flow, depth, x) - 1.0
        
        depth_low = 1e-8
        depth_high = self.max_depth

        # Iterative bisection 
        for _ in range(max_iterations):
            depth_mid = 0.5 * (depth_low + depth_high)

            residual = residual_froude(depth_mid)

            if abs(residual) < tolerance:
                return depth_mid
            
            if residual > 0:
                # Fr > 1: depth is too shallow
                depth_low  = depth_mid
            else:
                # Fr < 1: depth is too deep
                depth_high  = depth_mid

        return 0.5 * (depth_low + depth_high)
    
    def apply_fitting_loss(self, flow, depth, energy_grade, fitting, direction):
        # This assumes the K is defined by the velocity at position x when this
        # may not be valid for some fittings e.g. contraction, expansion, entrance or exit
        # and therefore a heuristic using the direction of flow is needed.

        x = fitting["position_by_x"]

        V = self.velocity(flow, depth, x)

        K = self.k_value(fitting)

        fitting_loss = K * V**2 / (2 * G)

        H_next = energy_grade - direction * fitting_loss

        E_next = H_next - self.z_value(x)

        return H_next, E_next, fitting_loss

    def standard_step(self, flow, known_state, x_from, x_to, tolerance=1e-6, regime="subcritical"):
        # Standard step method - used as the default solver method as it is direction agnostic

        # For any steady state flow:

        #       H = z + E = z + y + velocity head

        #       H up = H down + head loss

        # where 
        #       head loss ~= Sf_mean.Δx

        # therefore 
        #       H up - H down = Sf_mean.Δx

        # Positive Δx is defined as downstream flow i.e. head loss is proportionate to Sf_mean * Δx
           
        if not 0 <= x_from <= self.length:
            print(f"Warning: position of x_from {x_from} cannot be negative nor greater than the conduit length.")
            return

        if not 0 <= x_to <= self.length:
            print(f"Warning: position of x_to {x_to} cannot be negative nor greater than the conduit length.")
            return

        # For subcritical flow
        # UPSTREAM                          DOWNSTREAM

        # unknown  ← ← ← ← ← ←  known boundary
        

        # For supercritical flow
        # UPSTREAM                          DOWNSTREAM

        # known control  → → → → → → →   unknown

        energy_tolerance = 1e-3
        critical_tolerance = 5e-2

        if regime == "subcritical":
            pass

        elif regime == "supercritical":
            pass

        else:
            print("Warning: direction based on flow regime not defined.")
            return

        x = x_from
        y = known_state.depth
        H = known_state.energy_grade

        z = self.z_value(x)
        E = H - z
        Fr = self.froude_number(flow, y, x)
        head_loss = 0.0

        fittings = self.fittings.copy()

        direction = 1 if x_to > x_from else -1

        fittings = sorted(
            (
                fitting for fitting in self.fittings
                if min(x_from, x_to) <= fitting["position_by_x"] <= max(x_from, x_to)
            ), 
            key=lambda fitting: fitting["position_by_x"], reverse=(direction < 0)
        ) 

        fitting_index = 0

        delta_x = direction * min(abs(x_to - x_from) * 1e-4, 1e-3)

        while direction * (x_to - x) > 0:

            # ---------------------------------
            # Define next spatial section
            # ---------------------------------

            x_next = x + delta_x

            if direction * (x_next - x_to) > 0:
                x_next = x_to

            dx = x_next - x

            z_next = self.z_value(x_next)

            # ---------------------------------
            # Apply minor losses
            # ---------------------------------

            if fitting_index < len(fittings):

                fitting = fittings[fitting_index]

                x_fitting = fitting["position_by_x"]

                if direction > 0:
                    crossed = x < x_fitting <= x_next
                else:
                    crossed = x_next <= x_fitting < x

                # Apply discrete head losses for fittings
                if crossed:
                    H, E, fitting_loss = self.apply_fitting_loss(flow, y, H, fitting, direction)

                    y = self.depth_from_energy(flow, H, x, regime)

                    head_loss += fitting_loss

                    fitting_index += 1

            # ---------------------------------
            # Known friction slope
            # ---------------------------------

            Sf = self.manning_friction_slope(flow, y, x)

            Sf_mean = Sf

            # ---------------------------------
            # Standard-step iteration
            # ---------------------------------
            
            for _ in range(20):
                
                H_next = H - Sf_mean * dx

                E_next = H_next - z_next 

                yc = self.critical_depth(flow, x_next)
                
                Ec = self.specific_energy(flow, yc, x_next)

                if E_next <= Ec * (1 + energy_tolerance):
                    print("Critical-control event.") 
                    return # GVF status

                y_next = self.depth_from_energy(flow, E_next, x_next, regime)

                Sf_next = self.manning_friction_slope(flow, y_next, x_next)

                Sf_new = (Sf + Sf_next) / 2

                if abs(Sf_new - Sf_mean) < tolerance:
                    Sf_mean = Sf_new
                    break

                Sf_mean = Sf_new

            # ---------------------------------
            # Evaluate hydraulic state
            # ---------------------------------
                
            Fr_next = self.froude_number(flow, y_next, x_next)

            if y_next >= self.max_depth:
                return self.max_depth_passed(flow, y_next, x_next, H_next)

            # ---------------------------------
            # Accept step
            # ---------------------------------

            step_head_loss = Sf_mean * abs(dx)
            head_loss += step_head_loss
            x = x_next
            y = y_next
            z = z_next
            H = H_next
            E = E_next
            Fr = Fr_next

        freeboard = self.max_depth - y
        
        if freeboard <= 0:
            print(f"Warning: Freeboard of {freeboard:.3f} for component {self.id}")

        print(f"Solving GVF by Standard Step Method for {self.id}:")
        print(f"Flow: {1000 * flow:.3f} l/s with a {regime} regime")
        print(f"Finishing depth:   {y:.3f} m")
        print(f"Freeboard:        {freeboard:.3f} m")
        print(f"Finishing Fr:      {Fr:.3f}")
        print("-----------------------------")

        if regime == "subcritical" and Fr >= 1.0:
            return # Something inconsistent occurred

        elif regime == "supercritical" and Fr <= 1.0:
            return # Something inconsistent occurred

        result = {
            "status": "complete",
            "regime": regime,
            "depth": y,
            "energy_grade": H,
            "hydraulic_grade": y + z,
            "specific_energy": E,
            "velocity": self.velocity(flow, y, x),
            "head_loss": head_loss
        }

        return result